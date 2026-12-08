"""Mind map model and browser regressions. All fixtures and downloads are temporary."""
import copy
from functools import partial
import http.server
import json
import os
from pathlib import Path
import struct
import tempfile
import threading
import unittest
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET
import zipfile

from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright
from pypdf import PdfReader


ROOT = Path(__file__).resolve().parents[1]
PREFIX = "/mind-map/"
BROWSER = os.environ.get("MIND_MAP_TEST_BROWSER", r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if not self.path.startswith(PREFIX):
            self.send_error(404)
            return
        self.path = "/" + self.path[len(PREFIX):]
        super().do_GET()


class MindMapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.temp.name)
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(ROOT)))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = os.environ.get("MIND_MAP_TEST_URL", f"http://localhost:{cls.server.server_port}{PREFIX}").rstrip("/") + "/"
        address = urlsplit(cls.url)
        cls.blob_origin = f"blob:{address.scheme}://{address.netloc}/"
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(executable_path=BROWSER)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.temp.cleanup()

    def setUp(self):
        self.context = self.browser.new_context(accept_downloads=True)
        self.requests = []
        self.errors = []
        self.context.on("request", lambda request: self.requests.append((request.method, request.url)))
        self.page = self.context.new_page()
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.goto(self.url)
        self.page.wait_for_function("document.querySelectorAll('[data-node]').length === 4")

    def tearDown(self):
        try:
            self.assertEqual(self.errors, [])
            requests = [(method, url) for method, url in self.requests if not url.startswith("edge://")]
            self.assertTrue(all(method == "GET" and (url.startswith(self.url) or url.startswith(self.blob_origin))
                                for method, url in requests), requests)
        finally:
            self.context.close()

    def label(self, text):
        self.page.locator("#label").fill(text)
        self.page.locator("#label").press("Enter")

    def save(self, control="save"):
        with self.page.expect_download() as event:
            self.page.locator(f"#{control}").click()
        output = self.dir / event.value.suggested_filename
        event.value.save_as(output)
        return output

    def model(self):
        return json.loads(self.save().read_text(encoding="utf-8"))

    def select(self, id):
        self.page.locator("#outline").select_option(id)

    def position(self, id):
        return self.page.locator(f'[data-node="{id}"]').evaluate("""element => {
          const matrix = element.transform.baseVal.consolidate().matrix;
          return {x: matrix.e, y: matrix.f};
        }""")

    def drag(self, id, dx, dy, release=True):
        self.page.locator("#map").scroll_into_view_if_needed()
        bounds = self.page.locator(f'[data-node="{id}"]').bounding_box()
        x, y = bounds["x"] + bounds["width"] / 2, bounds["y"] + bounds["height"] / 2
        self.page.mouse.move(x, y)
        self.page.mouse.down()
        self.page.mouse.move(x + dx, y + dy, steps=10)
        if release:
            self.page.mouse.up()

    def context_menu(self, id):
        self.page.locator(f'[data-node="{id}"]').click(button="right")
        self.assertTrue(self.page.locator("#node-menu").is_visible())

    def empty_context_menu(self):
        self.page.locator("#map").scroll_into_view_if_needed()
        bounds = self.page.locator("#map").bounding_box()
        point = {"x": round(bounds["x"] + bounds["width"] * .65), "y": round(bounds["y"] + bounds["height"] - 80)}
        self.assertTrue(self.page.evaluate(
            "p => !document.elementFromPoint(p.x, p.y).closest('[data-node]')", point
        ))
        position = self.page.locator("#viewport").evaluate("""(element, point) => {
          const p = new DOMPoint(point.x, point.y).matrixTransform(element.getScreenCTM().inverse());
          return {x:p.x, y:p.y};
        }""", point)
        self.page.mouse.click(point["x"], point["y"], button="right")
        self.assertTrue(self.page.locator("#menu-new-idea").is_visible())
        self.assertTrue(self.page.locator("#menu-add-child").is_hidden())
        return position

    def independent_idea(self):
        self.empty_context_menu()
        self.page.locator("#menu-new-idea").click()
        self.label("Independent idea")
        return self.page.locator("#outline").input_value()

    def library(self):
        return self.page.evaluate("JSON.parse(localStorage.getItem('justtools-mind-map.library.v1'))")

    def workspace(self):
        library = self.library()
        entry = next(entry for entry in library["maps"] if entry["id"] == library["activeId"])
        return dict(entry["workspace"], customColors=library.get("customColors", []))

    def wait_for_draft(self, text):
        self.page.wait_for_function("""text => {
          const library = JSON.parse(localStorage.getItem('justtools-mind-map.library.v1'));
          return library.maps.find(entry => entry.id === library.activeId).workspace.label === text;
        }""", arg=text)

    def zip_fixture(self, library, name="library-fixture.zip", compression=zipfile.ZIP_DEFLATED):
        path = self.dir / name
        with zipfile.ZipFile(path, "w", compression=compression) as archive:
            archive.writestr("library.json", json.dumps({"format": "justtools-mind-map-library", **library}))
        return path

    def open_library_zip(self, path):
        self.page.locator("#library-zip-file").set_input_files(path)
        self.page.locator("#library-import-dialog").wait_for(state="visible")

    def pdf_image(self, path, landscape):
        pdf = PdfReader(path)
        self.assertEqual(len(pdf.pages), 1)
        page = pdf.pages[0]
        width, height = float(page.mediabox.width), float(page.mediabox.height)
        self.assertEqual(width > height, landscape)
        self.assertAlmostEqual(min(width, height), 595.28, places=2)
        self.assertAlmostEqual(max(width, height), 841.89, places=2)
        self.assertEqual(len(page.images), 1)
        image = page.images[0].image.convert("RGB")
        matrix = [1, 0, 0, 1, 0, 0]
        operations = page.get_contents().operations
        self.assertEqual(sum(operator == b"Do" for _, operator in operations), 1)
        for operands, operator in operations:
            if operator == b"cm":
                a, b, c, d, e, f = map(float, operands)
                aa, bb, cc, dd, ee, ff = matrix
                matrix = [a * aa + b * cc, a * bb + b * dd, c * aa + d * cc,
                          c * bb + d * dd, e * aa + f * cc + ee, e * bb + f * dd + ff]
        draw_width, skew_y, skew_x, draw_height, x, y = matrix
        self.assertAlmostEqual(skew_x, 0)
        self.assertAlmostEqual(skew_y, 0)
        self.assertGreater(draw_width, 0)
        self.assertGreater(draw_height, 0)
        self.assertAlmostEqual(draw_width / draw_height, image.width / image.height)
        self.assertAlmostEqual(x, (width - draw_width) / 2)
        self.assertAlmostEqual(y, (height - draw_height) / 2)
        self.assertGreaterEqual(x, 24 - .001)
        self.assertGreaterEqual(y, 24 - .001)
        self.assertLessEqual(x + draw_width, width - 24 + .001)
        self.assertLessEqual(y + draw_height, height - 24 + .001)
        self.assertAlmostEqual(min(x, y), 24)
        return pdf, image

    def test_library_zip_round_trip_preserves_all_maps_names_settings_and_drafts(self):
        self.label("Project plan")
        self.page.locator("#color").fill("#123abc")
        self.page.locator("#color").dispatch_event("change")
        self.select("branch-0")
        self.page.locator("#add-child").click()
        self.label("A hidden child")
        self.select("branch-0")
        self.page.locator("#collapse").click()
        self.drag("branch-0", -25, 30)
        self.page.locator("#zoom-out").click()
        self.page.locator("#library-new").click()
        name = "Research <notes> & plans"
        self.page.locator("#map-name").fill(name)
        self.page.locator("#map-name").press("Enter")
        self.independent_idea()
        self.page.locator("#label").fill("")
        self.wait_for_draft("")
        backup = self.save("library-save-all")
        expected = self.library()
        with zipfile.ZipFile(backup) as archive:
            self.assertEqual(archive.namelist(), ["library.json"])
            self.assertIsNone(archive.testzip())
            payload = json.loads(archive.read("library.json"))
        self.assertEqual(payload.pop("format"), "justtools-mind-map-library")
        self.assertEqual(payload, expected)
        self.page.locator("#library-new").click()
        self.page.locator("#map-name-cancel").click()
        before = self.library()
        with self.page.expect_file_chooser() as chooser:
            self.page.locator("#library-open-zip").click()
        chooser.value.set_files(backup)
        self.page.locator("#library-import-dialog").wait_for(state="visible")
        self.assertTrue(self.page.locator("#library-import-cancel").evaluate("e => document.activeElement === e"))
        self.assertEqual(self.library(), before)
        self.page.locator("#library-import-cancel").click()
        self.assertEqual(self.library(), before)
        self.open_library_zip(backup)
        self.page.keyboard.press("Escape")
        self.assertEqual(self.library(), before)
        self.open_library_zip(backup)
        self.page.locator("#library-import-replace").click()
        self.assertEqual(self.library(), expected)
        self.assertEqual(self.page.locator("#map-title").text_content(), name)
        self.assertEqual(self.page.locator("#label").input_value(), "")
        self.assertTrue(self.page.locator("#undo").is_disabled())
        self.page.reload()
        self.assertEqual(self.library(), expected)
        self.assertEqual(self.page.locator("#map-list button").count(), 2)

    def test_library_zip_add_remaps_ids_and_names_without_changing_existing_maps(self):
        name = "X" + "\U0001f9e0" * 49 + "Y"
        self.page.locator("#library-rename").click()
        self.page.locator("#map-name").fill(name)
        self.page.locator("#map-name").press("Enter")
        self.page.locator("#library-new").click()
        self.page.locator("#map-name").fill(name)
        self.page.locator("#map-name").press("Enter")
        self.page.locator("#color").fill("#123abc")
        self.page.locator("#color").dispatch_event("change")
        backup = self.save("library-save-all")
        exported = self.library()
        self.page.locator("#color").fill("#fedcba")
        self.page.locator("#color").dispatch_event("change")
        before = self.library()
        self.open_library_zip(backup)
        self.page.locator("#library-import-add").click()
        after = self.library()
        self.assertEqual(after["maps"][:2], before["maps"])
        self.assertEqual(len({entry["id"] for entry in after["maps"]}), 4)
        prefix = "X" + "\U0001f9e0" * 48
        self.assertEqual([entry["name"] for entry in after["maps"][2:]], [prefix + " 2", prefix + " 3"])
        self.assertEqual([entry["workspace"] for entry in after["maps"][2:]],
                         [entry["workspace"] for entry in exported["maps"]])
        self.assertEqual(after["activeId"], after["maps"][-1]["id"])
        self.assertEqual(after["customColors"], ["#123abc", "#fedcba"])
        self.page.reload()
        self.assertEqual(self.library(), after)

    def test_library_zip_rejects_bad_backups_atomically_and_checks_crc(self):
        before = self.library()
        wrong_format = dict(before, format="another-app")
        duplicate = copy.deepcopy(before)
        duplicate["maps"].append(copy.deepcopy(duplicate["maps"][0]))
        invalid_inactive = copy.deepcopy(before)
        inactive = copy.deepcopy(invalid_inactive["maps"][0])
        inactive["id"] = "invalid-inactive"
        inactive["workspace"]["map"]["nodes"][1]["parent"] = "missing"
        invalid_inactive["maps"].append(inactive)
        cases = [
            (self.zip_fixture(wrong_format, "wrong-format.zip"), "not a JustTools"),
            (self.zip_fixture(dict(before, version=2), "wrong-version.zip"), "invalid saved settings"),
            (self.zip_fixture(duplicate, "duplicate-ids.zip"), "invalid map name or ID"),
            (self.zip_fixture(invalid_inactive, "invalid-inactive.zip"), None),
        ]
        malformed = self.dir / "malformed.zip"
        with zipfile.ZipFile(malformed, "w") as archive:
            archive.writestr("library.json", "{broken json")
        cases.append((malformed, "not valid JSON"))
        unexpected = self.dir / "unexpected-files.zip"
        with zipfile.ZipFile(unexpected, "w") as archive:
            archive.writestr("notes.txt", "Not a library backup")
        cases.append((unexpected, "Save all maps"))
        unsafe = self.dir / "unsafe-path.zip"
        with zipfile.ZipFile(unsafe, "w") as archive:
            archive.writestr("../library.json", json.dumps({"format": "justtools-mind-map-library", **before}))
        cases.append((unsafe, "Save all maps"))
        corrupt = self.zip_fixture(before, "bad-checksum.zip", compression=zipfile.ZIP_STORED)
        data = bytearray(corrupt.read_bytes())
        data[data.index(b"My big idea")] = ord("N")
        corrupt.write_bytes(data)
        cases.append((corrupt, "checksum"))
        for path, message in cases:
            with self.subTest(path=path.name):
                self.page.locator("#library-zip-file").set_input_files(path)
                self.page.wait_for_function(
                    "!document.querySelector('#library-open-zip').disabled && !document.querySelector('#error').hidden"
                )
                if message:
                    self.assertIn(message, self.page.locator("#error").text_content())
                self.assertTrue(self.page.locator("#library-import-dialog").is_hidden())
                self.assertEqual(self.library(), before)

    def test_library_zip_bounds_compressed_and_actual_expanded_size(self):
        before = self.library()
        large_file = self.dir / "oversized-file.zip"
        with large_file.open("wb") as file:
            file.truncate(25 * 1024 * 1024 + 1)
        expanded = self.dir / "oversized-content.zip"
        with zipfile.ZipFile(expanded, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("library.json", b" " * (50 * 1024 * 1024 + 1))
        forged = self.dir / "forged-size.zip"
        data = bytearray(expanded.read_bytes())
        struct.pack_into("<I", data, 22, 1)
        struct.pack_into("<I", data, data.rindex(b"PK\x01\x02") + 24, 1)
        forged.write_bytes(data)
        for path, message in [(large_file, "25 MB"), (expanded, "50 MB"), (forged, "50 MB")]:
            with self.subTest(path=path.name):
                self.page.locator("#library-zip-file").set_input_files(path)
                self.page.wait_for_function(
                    "!document.querySelector('#library-open-zip').disabled && !document.querySelector('#error').hidden"
                )
                self.assertIn(message, self.page.locator("#error").text_content())
                self.assertTrue(self.page.locator("#library-import-dialog").is_hidden())
                self.assertEqual(self.library(), before)

    def test_library_zip_import_storage_failure_keeps_downloadable_copy_and_can_recover(self):
        before = self.library()
        incoming = copy.deepcopy(before)
        incoming["maps"][0]["name"] = "Recovered library"
        backup = self.zip_fixture(incoming, "quota-import.zip")
        self.page.evaluate("""() => {
          window.originalSetItem = Storage.prototype.setItem;
          Storage.prototype.setItem = function(key, value) {
            if (key === 'justtools-mind-map.library.v1') throw new DOMException('Storage is full', 'QuotaExceededError');
            return window.originalSetItem.call(this, key, value);
          };
        }""")
        self.open_library_zip(backup)
        self.page.locator("#library-import-replace").click()
        self.assertIn("Automatic saving failed", self.page.locator("#storage-warning").text_content())
        self.assertEqual(self.library(), before)
        self.assertEqual(self.page.locator("#map-title").text_content(), "Recovered library")
        with zipfile.ZipFile(self.save("library-save-all")) as archive:
            self.assertEqual(json.loads(archive.read("library.json"))["maps"][0]["name"], "Recovered library")
        self.page.evaluate("() => { Storage.prototype.setItem = window.originalSetItem; }")
        self.page.locator("#fit").click()
        self.assertTrue(self.page.locator("#storage-warning").is_hidden())
        self.page.reload()
        self.assertEqual(self.library()["maps"][0]["name"], "Recovered library")

    def test_library_zip_export_failure_does_not_mark_maps_as_backed_up(self):
        self.label("Keep these unsaved changes")
        before = self.library()
        self.page.evaluate("""() => {
          window.originalGenerateZip = JSZip.prototype.generateAsync;
          JSZip.prototype.generateAsync = () => Promise.reject(new Error('ZIP creation failed'));
        }""")
        self.page.locator("#library-save-all").click()
        self.page.wait_for_function(
            "!document.querySelector('#library-save-all').disabled && !document.querySelector('#error').hidden"
        )
        self.assertIn("ZIP creation failed", self.page.locator("#error").text_content())
        self.assertEqual(self.library(), before)
        self.page.evaluate("() => { JSZip.prototype.generateAsync = window.originalGenerateZip; }")
        with zipfile.ZipFile(self.save("library-save-all")) as archive:
            self.assertIsNone(archive.testzip())

    def test_library_migrates_existing_workspace_without_changing_legacy_backup(self):
        self.label("Existing project")
        self.page.locator("#color").fill("#123abc")
        self.page.locator("#color").dispatch_event("change")
        self.drag("branch-0", -30, 45)
        self.select("branch-1")
        self.page.locator("#zoom-out").click()
        self.page.locator("#label").fill("Unfinished legacy label")
        self.wait_for_draft("Unfinished legacy label")
        snapshot = self.workspace()
        legacy = json.dumps(snapshot)
        self.page.evaluate("""raw => {
          localStorage.setItem('justtools-mind-map.workspace.v1', raw);
          localStorage.removeItem('justtools-mind-map.library.v1');
        }""", legacy)
        self.page.reload()
        self.page.wait_for_function("document.querySelector('#app-version').textContent.endsWith('(ready)')")
        self.assertEqual(self.workspace(), snapshot)
        self.assertEqual(self.library()["maps"][0]["name"], "Existing project")
        self.assertEqual(self.page.locator("#label").input_value(), "Unfinished legacy label")
        self.assertEqual(self.page.locator("#outline").input_value(), "branch-1")
        self.assertEqual(self.page.locator("#map-list button").count(), 1)
        self.assertTrue(self.page.locator("#storage-warning").is_hidden())
        self.assertEqual(self.page.evaluate(
            "localStorage.getItem('justtools-mind-map.workspace.v1')"
        ), legacy)
        self.page.reload()
        self.assertEqual(len(self.library()["maps"]), 1)
        self.assertEqual(self.workspace()["map"], snapshot["map"])

    def test_library_switching_preserves_each_map_view_selection_and_empty_draft(self):
        first_id = self.library()["activeId"]
        self.label("First project")
        self.select("branch-0")
        self.page.locator("#add-child").click()
        self.label("First project child")
        self.select("branch-0")
        self.page.locator("#collapse").click()
        self.drag("branch-0", -35, 40)
        self.page.locator("#zoom-out").click()
        first = self.workspace()
        self.page.locator("#library-new").click()
        second_id = self.library()["activeId"]
        self.assertNotEqual(first_id, second_id)
        self.assertEqual(self.page.locator("#map-list button").count(), 2)
        self.assertTrue(self.page.locator("#replace-dialog").is_hidden())
        self.assertEqual(self.page.locator("[data-node]").count(), 1)
        self.page.locator("#map-name").fill("Second project")
        self.page.locator("#map-name").press("Enter")
        self.label("Second central idea")
        self.page.locator("#add-child").click()
        self.label("Second project child")
        second = self.workspace()
        self.page.locator(f'[data-map-id="{first_id}"]').click()
        self.assertEqual(self.workspace()["map"], first["map"])
        self.assertEqual(self.workspace()["view"], first["view"])
        self.assertEqual(self.page.locator("#outline").input_value(), first["selected"])
        self.assertTrue(self.page.locator("#undo").is_disabled())
        self.assertTrue(self.page.locator("#redo").is_disabled())
        self.page.locator("#label").fill("")
        self.page.locator(f'[data-map-id="{second_id}"]').click()
        self.assertEqual(self.workspace()["map"], second["map"])
        self.assertEqual(self.workspace()["view"], second["view"])
        self.assertEqual(self.page.locator("#outline").input_value(), second["selected"])
        self.page.locator(f'[data-map-id="{first_id}"]').click()
        self.assertEqual(self.page.locator("#label").input_value(), "")
        self.assertEqual(self.workspace()["map"], first["map"])
        self.page.reload()
        self.assertEqual(self.library()["activeId"], first_id)
        self.assertEqual(len(self.library()["maps"]), 2)
        self.assertEqual(self.page.locator("#label").input_value(), "")
        self.assertEqual(self.page.locator('[aria-current="true"][data-map-id]').count(), 1)
        self.page.locator(f'[data-map-id="{second_id}"]').click()
        self.assertEqual(self.workspace()["map"], second["map"])
        self.assertEqual(self.page.locator("#map-title").text_content(), "Second project")

    def test_library_names_validate_cancel_persist_and_export_only_selected_map(self):
        first_id = self.library()["activeId"]
        self.label("First map idea")
        self.page.locator("#library-rename").click()
        self.page.locator("#map-name").fill(" ")
        self.page.locator("#map-name").press("Enter")
        self.assertIn("1 to 100", self.page.locator("#error").text_content())
        self.assertTrue(self.page.locator("#map-name-form").is_visible())
        self.page.locator("#map-name").press("Escape")
        self.assertEqual(self.library()["maps"][0]["name"], "My big idea")
        self.page.locator("#library-rename").click()
        name = "Work <ideas> & plans"
        self.page.locator("#map-name").fill(name)
        self.page.locator("#map-name").press("Enter")
        self.assertEqual(self.page.locator("#map-title").text_content(), name)
        self.assertEqual(self.page.locator("#map-list .map-entry-name").text_content(), name)
        self.assertEqual(self.page.locator("#map-list ideas").count(), 0)
        first = self.workspace()["map"]
        self.page.locator("#new").click()
        self.label("Only the second map")
        second_id = self.library()["activeId"]
        project = self.save("library-save")
        self.assertEqual(project.name, "New mind map.json")
        data = json.loads(project.read_text(encoding="utf-8"))
        self.assertEqual(set(data), {"format", "version", "nodes"})
        self.assertEqual([node["text"] for node in data["nodes"]], ["Only the second map"])
        self.page.locator(f'[data-map-id="{first_id}"]').click()
        project = self.save("library-save")
        self.assertEqual(project.name, "Work -ideas- & plans.json")
        self.assertEqual(json.loads(project.read_text(encoding="utf-8")), first)
        self.page.reload()
        self.assertEqual(self.page.locator("#map-title").text_content(), name)
        self.page.locator(f'[data-map-id="{second_id}"]').click()
        self.assertEqual(self.page.locator("#label").input_value(), "Only the second map")

    def test_library_double_click_renames_clicked_map_and_keeps_other_maps(self):
        self.page.set_viewport_size({"width": 1440, "height": 900})
        first_id = self.library()["activeId"]
        first = self.workspace()["map"]
        self.page.locator("#library-new").click()
        self.page.locator("#map-name").fill("Other project")
        self.page.locator("#map-name").press("Enter")
        self.label("Other project's ideas")
        other = next(entry for entry in self.library()["maps"] if entry["id"] != first_id)
        self.page.evaluate("window.scrollTo(0, 0)")
        entry = self.page.locator(f'[data-map-id="{first_id}"]')
        entry.locator(".map-entry-name").dblclick()
        editor = self.page.locator("[data-map-name-editor]")
        self.assertTrue(self.page.locator("#map-name-form").is_hidden())
        self.assertTrue(entry.is_hidden())
        self.assertTrue(editor.evaluate(
            "(e, id) => e.closest('li').querySelector('[data-map-id]').dataset.mapId === id", first_id
        ))
        self.assertGreater(editor.bounding_box()["width"], 50)
        self.assertEqual(self.library()["activeId"], first_id)
        self.assertEqual(editor.input_value(), "My big idea")
        self.assertTrue(editor.evaluate(
            "e => document.activeElement === e && e.selectionStart === 0 && e.selectionEnd === e.value.length"
        ))
        editor.fill("Renamed from library")
        editor.press("Enter")
        self.assertEqual(entry.text_content(), "Renamed from library")
        self.assertEqual(self.page.locator("#map-title").text_content(), "Renamed from library")
        self.assertEqual(self.workspace()["map"], first)
        self.assertEqual(next(item for item in self.library()["maps"] if item["id"] != first_id), other)
        self.assertTrue(entry.evaluate("e => document.activeElement === e"))
        entry.dblclick()
        editor.fill("Discard this name")
        editor.press("Escape")
        self.assertEqual(entry.text_content(), "Renamed from library")
        self.assertTrue(entry.evaluate("e => document.activeElement === e"))
        self.page.reload()
        self.assertEqual(self.page.locator("#map-title").text_content(), "Renamed from library")

    def test_library_title_renames_with_mouse_or_keyboard_and_preserves_idea_draft(self):
        original = self.workspace()["map"]
        self.page.locator("#label").fill("")
        title = self.page.locator("#map-title")
        title.click()
        editor = self.page.locator("[data-map-name-editor]")
        self.assertTrue(self.page.locator("#map-name-form").is_hidden())
        self.assertTrue(title.is_hidden())
        self.assertTrue(editor.evaluate("e => e.parentElement === document.querySelector('#map-title').parentElement"))
        self.assertGreater(editor.bounding_box()["width"], 100)
        self.assertTrue(editor.evaluate("e => document.activeElement === e"))
        editor.fill(" ")
        editor.press("Enter")
        self.assertIn("1 to 100", self.page.locator("#error").text_content())
        self.assertEqual(title.text_content(), "My big idea")
        editor.fill("Renamed from title")
        editor.press("Enter")
        self.assertEqual(title.text_content(), "Renamed from title")
        self.assertEqual(self.page.locator("#map-list .map-entry-name").text_content(), "Renamed from title")
        self.assertEqual(self.workspace()["map"], original)
        self.assertEqual(self.page.locator("#label").input_value(), "")
        self.assertTrue(title.evaluate("e => document.activeElement === e"))
        title.dblclick()
        editor.fill("Discard title edit")
        editor.press("Escape")
        self.assertEqual(title.text_content(), "Renamed from title")
        self.assertTrue(title.evaluate("e => document.activeElement === e"))
        self.page.set_viewport_size({"width": 375, "height": 800})
        title.press("Enter")
        editor.fill("Mobile title")
        editor.press("Enter")
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        self.page.reload()
        self.assertEqual(title.text_content(), "Mobile title")
        self.assertEqual(self.workspace()["map"], original)
        self.assertEqual(self.page.locator("#label").input_value(), "")

    def test_library_inline_name_commits_on_blur_and_invalid_name_blocks_switching(self):
        first_id = self.library()["activeId"]
        self.page.locator("#library-new").click()
        second_id = self.library()["activeId"]
        self.page.locator("#map-name-cancel").click()
        self.page.locator("#map-title").click()
        editor = self.page.locator("[data-map-name-editor]")
        editor.fill("Saved by clicking away")
        project = self.save("library-save")
        self.assertEqual(project.name, "Saved by clicking away.json")
        self.assertEqual(editor.count(), 0)
        self.assertEqual(self.page.locator("#map-title").text_content(), "Saved by clicking away")
        self.page.locator(f'[data-map-id="{second_id}"]').dblclick()
        editor.fill(" ")
        self.page.locator(f'[data-map-id="{first_id}"]').click()
        self.assertIn("1 to 100", self.page.locator("#error").text_content())
        self.assertEqual(self.library()["activeId"], second_id)
        self.assertTrue(editor.evaluate("e => document.activeElement === e"))
        editor.press("Escape")
        self.assertEqual(editor.count(), 0)
        self.page.locator(f'[data-map-id="{first_id}"]').click()
        self.assertEqual(self.library()["activeId"], first_id)
        self.page.locator("#map-title").click()
        editor.fill("Applied with Tab")
        editor.press("Tab")
        self.assertEqual(editor.count(), 0)
        self.assertEqual(self.page.locator("#map-title").text_content(), "Applied with Tab")
        self.page.reload()
        self.assertEqual(self.page.locator("#map-title").text_content(), "Applied with Tab")

    def test_library_switches_on_first_click_while_committing_sidebar_or_inline_text(self):
        first_id = self.library()["activeId"]
        self.page.locator("#library-new").click()
        second_id = self.library()["activeId"]
        self.page.locator("#label").fill("Finish this sidebar edit")
        self.page.locator(f'[data-map-id="{first_id}"]').click()
        self.assertEqual(self.library()["activeId"], first_id)
        second = next(entry for entry in self.library()["maps"] if entry["id"] == second_id)
        self.assertEqual(second["workspace"]["map"]["nodes"][0]["text"], "Finish this sidebar edit")
        self.page.locator(f'[data-map-id="{second_id}"]').click()
        self.page.locator('[data-node="root"]').dblclick()
        self.page.locator("[data-inline-editor]").fill("Finish this inline edit")
        self.page.locator(f'[data-map-id="{first_id}"]').click()
        self.assertEqual(self.library()["activeId"], first_id)
        second = next(entry for entry in self.library()["maps"] if entry["id"] == second_id)
        self.assertEqual(second["workspace"]["map"]["nodes"][0]["text"], "Finish this inline edit")

    def test_library_delete_requires_confirmation_keeps_other_maps_and_replaces_last(self):
        first_id = self.library()["activeId"]
        first = self.workspace()["map"]
        self.page.locator("#library-new").click()
        second_id = self.library()["activeId"]
        self.page.locator("#library-remove").click()
        self.assertIn("New mind map", self.page.locator("#delete-map-message").text_content())
        self.page.locator("#delete-map-cancel").click()
        self.assertEqual(len(self.library()["maps"]), 2)
        self.assertEqual(self.library()["activeId"], second_id)
        self.page.locator("#library-remove").click()
        self.page.locator("#delete-map-confirm").click()
        self.assertEqual(self.library()["activeId"], first_id)
        self.assertEqual(self.workspace()["map"], first)
        self.assertTrue(self.page.locator("#undo").is_disabled())
        self.page.reload()
        self.assertEqual(len(self.library()["maps"]), 1)
        self.assertEqual(self.library()["activeId"], first_id)
        self.page.locator("#library-remove").click()
        self.page.keyboard.press("Escape")
        self.assertEqual(len(self.library()["maps"]), 1)
        self.page.locator("#label").fill("")
        self.page.locator("#library-remove").click()
        self.page.locator("#delete-map-confirm").click()
        self.assertNotEqual(self.library()["activeId"], first_id)
        self.assertEqual(len(self.library()["maps"]), 1)
        self.assertEqual(self.page.locator("[data-node]").count(), 1)
        self.assertEqual(self.page.locator("#label").input_value(), "My big idea")
        root = self.page.locator('[data-node="root"]').bounding_box()
        canvas = self.page.locator("#map").bounding_box()
        self.assertGreater(root["x"], canvas["x"])
        self.assertGreater(root["y"], canvas["y"])
        self.assertLess(root["x"] + root["width"], canvas["x"] + canvas["width"])
        self.assertLess(root["y"] + root["height"], canvas["y"] + canvas["height"])
        self.page.reload()
        self.assertEqual(len(self.library()["maps"]), 1)
        self.assertEqual(self.page.locator("[data-node]").count(), 1)

    def test_library_invalid_inactive_map_is_not_discarded_or_overwritten(self):
        self.page.locator("#library-new").click()
        library = self.library()
        library["maps"][0]["workspace"]["map"]["nodes"][1]["parent"] = "missing-parent"
        raw = json.dumps(library)
        self.page.evaluate("raw => localStorage.setItem('justtools-mind-map.library.v1', raw)", raw)
        self.page.reload()
        self.assertIn("Could not restore", self.page.locator("#storage-warning").text_content())
        self.label("Keep a recoverable working copy")
        self.assertEqual(self.model()["nodes"][0]["text"], "Keep a recoverable working copy")
        self.assertEqual(self.page.evaluate("localStorage.getItem('justtools-mind-map.library.v1')"), raw)

    def test_library_rename_failure_warns_for_metadata_only_changes_and_can_recover(self):
        old_name = self.library()["maps"][0]["name"]
        self.page.evaluate("""() => {
          window.originalSetItem = Storage.prototype.setItem;
          Storage.prototype.setItem = function(key, value) {
            if (key === 'justtools-mind-map.library.v1') throw new DOMException('Storage is full', 'QuotaExceededError');
            return window.originalSetItem.call(this, key, value);
          };
        }""")
        self.page.locator("#library-rename").click()
        self.page.locator("#map-name").fill("Unsaved folder name")
        self.page.locator("#map-name").press("Enter")
        self.assertIn("Automatic saving failed", self.page.locator("#storage-warning").text_content())
        self.assertEqual(self.library()["maps"][0]["name"], old_name)
        self.assertEqual(self.page.locator("#map-title").text_content(), "Unsaved folder name")
        self.assertTrue(self.page.evaluate("""() => {
          const event = new Event('beforeunload', {cancelable: true});
          window.dispatchEvent(event);
          return event.defaultPrevented;
        }"""))
        self.page.evaluate("() => { Storage.prototype.setItem = window.originalSetItem; }")
        self.page.locator("#library-rename").click()
        self.page.locator("#map-name-cancel").click()
        self.assertTrue(self.page.locator("#storage-warning").is_hidden())
        self.assertEqual(self.library()["maps"][0]["name"], "Unsaved folder name")

    def test_library_long_names_fit_desktop_tablet_and_phone(self):
        self.page.locator("#library-rename").click()
        self.page.locator("#map-name").fill("W" * 100)
        self.page.locator("#map-name").press("Enter")
        for width in [1440, 1024, 820, 375]:
            with self.subTest(width=width):
                self.page.set_viewport_size({"width": width, "height": 900})
                self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                self.assertTrue(self.page.locator("#map").is_visible())
                self.assertTrue(self.page.locator("#map-list button").is_visible())
        self.page.locator("#library-new").click()
        self.assertEqual(self.page.locator("#map-list button").count(), 2)
        self.page.locator("#map-list button").first.click()
        self.assertEqual(self.page.locator("[data-node]").count(), 4)

    def test_color_presets_apply_to_selected_idea_and_follow_history(self):
        palette = self.page.locator("#color-palette")
        self.assertEqual(palette.locator("button").count(), 10)
        self.select("branch-1")
        red = palette.locator('[data-color="#b84f4f"]')
        red.click()
        self.assertEqual(self.page.locator('[data-node="branch-1"] > rect').get_attribute("stroke"), "#b84f4f")
        self.assertEqual(self.page.locator('[data-edge-child="branch-1"]').get_attribute("stroke"), "#b84f4f")
        self.assertEqual(self.page.locator("#color").input_value(), "#b84f4f")
        self.assertEqual(red.get_attribute("aria-pressed"), "true")
        self.assertTrue(red.evaluate("e => document.activeElement === e"))
        orange = palette.locator('[data-color="#b96b28"]')
        orange.focus()
        orange.press("Space")
        self.assertEqual(orange.get_attribute("aria-pressed"), "true")
        self.assertEqual(red.get_attribute("aria-pressed"), "false")
        self.page.locator("#undo").click()
        self.assertEqual(red.get_attribute("aria-pressed"), "true")
        self.page.locator("#redo").click()
        self.assertEqual(orange.get_attribute("aria-pressed"), "true")
        self.select("root")
        self.assertEqual(palette.locator('[data-color="#43826b"]').get_attribute("aria-pressed"), "true")
        self.assertEqual(self.page.locator('[data-node="root"] > rect').get_attribute("fill"), "#43826b")

    def test_custom_color_becomes_reusable_swatch_and_survives_reopening(self):
        color = "#123abc"
        self.page.locator("#color").fill(color)
        self.page.locator("#color").dispatch_event("change")
        swatch = self.page.locator(f'#color-palette [data-color="{color}"]')
        self.assertEqual(swatch.get_attribute("aria-pressed"), "true")
        self.assertEqual(self.page.locator("#color-palette button").count(), 11)
        self.select("branch-0")
        self.assertEqual(swatch.get_attribute("aria-pressed"), "false")
        swatch.click()
        self.assertEqual(self.page.locator('[data-node="branch-0"] > rect').get_attribute("stroke"), color)
        self.page.locator("#color").fill(color)
        self.page.locator("#color").dispatch_event("change")
        self.assertEqual(self.page.locator("#color-palette button").count(), 11)
        self.page.reload()
        self.assertEqual(swatch.get_attribute("aria-pressed"), "true")
        self.assertEqual(self.workspace()["customColors"], [color])
        self.page.locator("#new").click()
        self.assertEqual(swatch.count(), 1)
        self.page.reload()
        swatch.click()
        self.assertEqual(self.page.locator('[data-node="root"] > rect').get_attribute("fill"), color)

    def test_color_palette_restores_workspaces_without_custom_colors(self):
        snapshot = self.library()
        del snapshot["customColors"]
        self.page.evaluate(
            "snapshot => localStorage.setItem('justtools-mind-map.library.v1', JSON.stringify(snapshot))", snapshot
        )
        self.page.reload()
        self.assertTrue(self.page.locator("#storage-warning").is_hidden())
        self.assertEqual(self.page.locator("#color-palette button").count(), 10)
        self.assertEqual(self.workspace()["map"], snapshot["maps"][0]["workspace"]["map"])

    def test_invalid_saved_custom_colors_are_not_overwritten(self):
        snapshot = self.library()
        snapshot["customColors"] = ["not a color"]
        self.page.evaluate(
            "snapshot => localStorage.setItem('justtools-mind-map.library.v1', JSON.stringify(snapshot))", snapshot
        )
        self.page.reload()
        self.assertIn("invalid custom colors", self.page.locator("#storage-warning").text_content())
        self.assertEqual(self.library(), snapshot)

    def test_inline_names_follow_keyboard_child_and_sibling_creation(self):
        self.page.locator('[data-node="root"]').focus()
        self.page.keyboard.press("Tab")
        editor = self.page.locator("[data-inline-editor]")
        child = self.page.locator("#outline").input_value()
        self.assertEqual(editor.evaluate("e => e.closest('[data-node]').dataset.node"), child)
        self.assertTrue(editor.evaluate("e => document.activeElement === e"))
        self.page.keyboard.type("Research")
        self.assertEqual(self.page.locator("#label").input_value(), "Research")
        self.wait_for_draft("Research")
        editor.press("Enter")
        self.assertEqual(editor.count(), 0)
        self.assertEqual(self.page.locator(f'[data-node="{child}"]').get_attribute("aria-label"), "Research")
        self.page.keyboard.press("Enter")
        sibling = self.page.locator("#outline").input_value()
        editor.fill("Planning")
        editor.press("Tab")
        self.assertEqual(self.page.locator("[data-node]").count(), 6)
        self.assertTrue(self.page.locator(f'[data-node="{sibling}"]').evaluate("e => document.activeElement === e"))
        data = self.workspace()["map"]
        for id in [child, sibling]:
            self.assertEqual(next(node for node in data["nodes"] if node["id"] == id)["parent"], "root")

    def test_inline_names_cancel_and_validate_without_deleting_bubbles(self):
        self.page.locator("#add-child").click()
        editor = self.page.locator("[data-inline-editor]")
        editor.fill("Temporary")
        editor.press("Home")
        editor.press("Delete")
        self.assertEqual(self.page.locator("[data-node]").count(), 5)
        self.assertEqual(editor.input_value(), "emporary")
        editor.press("Escape")
        self.assertEqual(editor.count(), 0)
        self.assertEqual(self.page.locator("#label").input_value(), "New idea")
        self.page.locator("#undo").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 4)
        self.page.locator("#add-child").click()
        editor.fill("   ")
        editor.press("Enter")
        self.assertTrue(self.page.locator("#error").is_visible())
        self.assertTrue(editor.evaluate("e => document.activeElement === e"))
        editor.fill("A valid name")
        editor.press("Enter")
        self.assertTrue(self.page.locator("#error").is_hidden())
        self.assertEqual(self.workspace()["map"]["nodes"][-1]["text"], "A valid name")

    def test_inline_names_for_context_menu_ideas_and_branches_commit_on_outside_click(self):
        self.empty_context_menu()
        self.page.locator("#menu-new-idea").click()
        id = self.page.locator("#outline").input_value()
        editor = self.page.locator("[data-inline-editor]")
        editor.fill("An independent thought")
        editor.click()
        editor.dispatch_event("contextmenu")
        self.assertTrue(self.page.locator("#node-menu").is_hidden())
        self.assertFalse(self.page.locator("#add-child").is_disabled())
        self.page.locator("#fit").click()
        self.assertEqual(editor.count(), 0)
        self.assertEqual(self.page.locator(f'[data-node="{id}"]').get_attribute("aria-label"), "An independent thought")
        self.context_menu(id)
        self.page.locator("#menu-add-child").click()
        child = self.page.locator("#outline").input_value()
        editor.fill("A subtopic")
        editor.press("Enter")
        self.context_menu(child)
        self.page.locator("#menu-add-sibling").click()
        sibling = self.page.locator("#outline").input_value()
        editor.fill("Another subtopic")
        self.page.locator('[data-node="root"]').click()
        self.assertEqual(editor.count(), 0)
        self.page.reload()
        data = self.workspace()["map"]
        self.assertIsNone(next(node for node in data["nodes"] if node["id"] == id)["parent"])
        for node_id, text in [(child, "A subtopic"), (sibling, "Another subtopic")]:
            node = next(node for node in data["nodes"] if node["id"] == node_id)
            self.assertEqual((node["parent"], node["text"]), (id, text))

    def test_autosave_reopens_map_positions_colors_collapse_view_and_draft(self):
        id = self.independent_idea()
        self.page.locator("#add-child").click()
        self.label("Remember this child")
        self.select(id)
        self.page.locator("#collapse").click()
        self.drag(id, -25, -30)
        self.page.locator("#color").fill("#9868a8")
        self.page.locator("#color").dispatch_event("change")
        self.page.locator("#zoom-out").click()
        self.page.locator("#label").fill("An unfinished label")
        self.wait_for_draft("An unfinished label")
        self.assertEqual(next(node for node in self.workspace()["map"]["nodes"] if node["id"] == id)["text"], "Independent idea")
        self.page.locator("#label").press("Tab")
        expected = self.workspace()
        self.page.close()
        self.page = self.context.new_page()
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.goto(self.url)
        self.page.wait_for_function("document.querySelector('#app-version').textContent.endsWith('(ready)')")
        self.assertEqual(self.workspace()["map"], expected["map"])
        self.assertEqual(self.workspace()["view"], expected["view"])
        self.assertEqual(self.page.locator("#outline").input_value(), id)
        self.assertEqual(self.page.locator("#label").input_value(), "An unfinished label")
        self.assertEqual(self.page.locator("[data-node]").count(), 5)
        self.assertEqual(self.page.locator("#color").input_value(), "#9868a8")
        self.assertEqual(self.page.locator("#save-state").text_content(), "SAVED IN THIS BROWSER")
        self.page.locator("#label").fill("")
        self.page.reload()
        self.assertEqual(self.page.locator("#label").input_value(), "")
        self.assertEqual(self.workspace()["map"], expected["map"])

    def test_autosave_write_failure_is_visible_and_can_recover(self):
        before = self.workspace()
        self.page.evaluate("""() => {
          window.originalSetItem = Storage.prototype.setItem;
          Storage.prototype.setItem = function(key, value) {
            if (key === 'justtools-mind-map.library.v1') throw new DOMException('Storage is full', 'QuotaExceededError');
            return window.originalSetItem.call(this, key, value);
          };
        }""")
        self.label("Keep this work")
        self.assertTrue(self.page.locator("#storage-warning").is_visible())
        self.assertIn("Automatic saving failed", self.page.locator("#storage-warning").text_content())
        self.assertEqual(self.page.locator("#save-state").text_content(), "BROWSER SAVE UNAVAILABLE")
        self.assertEqual(self.workspace(), before)
        self.assertEqual(self.model()["nodes"][0]["text"], "Keep this work")
        self.page.evaluate("() => { Storage.prototype.setItem = window.originalSetItem; }")
        self.label("Saving works again")
        self.assertTrue(self.page.locator("#storage-warning").is_hidden())
        self.assertEqual(self.workspace()["map"]["nodes"][0]["text"], "Saving works again")

    def test_autosave_corrupt_save_is_not_overwritten(self):
        self.page.evaluate("localStorage.setItem('justtools-mind-map.library.v1', '{broken json')")
        self.page.reload()
        self.assertIn("Could not restore", self.page.locator("#storage-warning").text_content())
        self.label("A recoverable new map")
        self.assertEqual(self.page.evaluate(
            "localStorage.getItem('justtools-mind-map.library.v1')"
        ), "{broken json")
        self.assertEqual(self.model()["nodes"][0]["text"], "A recoverable new map")

    def test_autosave_blocked_storage_keeps_editor_usable(self):
        self.page.add_init_script("""(() => {
          const original = Storage.prototype.getItem;
          Storage.prototype.getItem = function(key) {
            if (key === 'justtools-mind-map.library.v1') throw new DOMException('Storage is blocked', 'SecurityError');
            return original.call(this, key);
          };
        })()""")
        self.page.reload()
        self.assertIn("Storage is blocked", self.page.locator("#storage-warning").text_content())
        self.label("Download instead")
        self.assertEqual(self.model()["nodes"][0]["text"], "Download instead")
        self.assertEqual(self.page.locator("#save-state").text_content(), "BROWSER SAVE UNAVAILABLE")
        self.context_menu("root")
        self.page.keyboard.press("Escape")
        self.page.locator('[data-node="root"]').dblclick()
        self.assertEqual(self.page.locator("[data-node]").count(), 1)

    def test_autosave_other_tab_cannot_overwrite_newer_work(self):
        self.label("First copy")
        other = self.context.new_page()
        other.on("pageerror", lambda error: self.errors.append(str(error)))
        other.goto(self.url)
        other.locator("#label").fill("Newer copy")
        other.locator("#label").press("Enter")
        self.page.wait_for_function("!document.querySelector('#storage-warning').hidden")
        self.assertIn("Another tab", self.page.locator("#storage-warning").text_content())
        self.label("Keep the older tab too")
        self.assertEqual(self.workspace()["map"]["nodes"][0]["text"], "Newer copy")
        self.assertEqual(self.model()["nodes"][0]["text"], "Keep the older tab too")
        self.assertEqual(self.workspace()["map"]["nodes"][0]["text"], "Newer copy")
        other.close()

    def test_autosave_replacement_remains_confirmed_after_reopening(self):
        replacement = self.workspace()["map"]
        replacement["nodes"] = replacement["nodes"][:1]
        project = self.dir / "replacement-after-reopen.json"
        project.write_text(json.dumps(replacement), encoding="utf-8")
        self.label("Do not replace without asking")
        self.page.reload()
        self.page.locator("#file").set_input_files(project)
        self.page.locator("#replace-dialog").wait_for(state="visible")
        self.page.locator("#keep").click()
        self.assertEqual(self.page.locator("#label").input_value(), "Do not replace without asking")
        self.page.locator("#file").set_input_files(project)
        self.page.locator("#replace").click()
        self.page.reload()
        self.assertEqual(self.page.locator("[data-node]").count(), 1)
        self.assertEqual(self.page.locator("#label").input_value(), "My big idea")

    def test_empty_space_menu_creates_independent_idea_at_panned_zoomed_point(self):
        self.select("branch-1")
        self.page.locator("#zoom-out").click()
        self.page.locator("#map").scroll_into_view_if_needed()
        bounds = self.page.locator("#map").bounding_box()
        self.page.mouse.move(bounds["x"] + 15, bounds["y"] + 15)
        self.page.mouse.down()
        self.page.mouse.move(bounds["x"] + 55, bounds["y"] + 35, steps=5)
        self.page.mouse.up()
        root_position = self.position("root")
        expected = self.empty_context_menu()
        self.assertEqual(self.page.locator("#outline").input_value(), "branch-1")
        self.page.keyboard.press("ArrowDown")
        self.assertTrue(self.page.locator("#menu-new-idea").evaluate("e => document.activeElement === e"))
        self.page.keyboard.press("Enter")
        id = self.page.locator("#outline").input_value()
        self.assertTrue(self.page.locator("[data-inline-editor]").evaluate("e => document.activeElement === e"))
        self.assertEqual(self.page.locator("[data-node]").count(), 5)
        self.assertEqual(self.page.locator(f'[data-edge-child="{id}"]').count(), 0)
        self.assertEqual(self.position("root"), root_position)
        data = self.model()
        idea = next(node for node in data["nodes"] if node["id"] == id)
        self.assertEqual(data["version"], 2)
        self.assertIsNone(idea["parent"])
        for axis in ["x", "y"]:
            self.assertAlmostEqual(idea["position"][axis], expected[axis], delta=.01)
        self.page.locator("#undo").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 4)
        self.page.locator("#redo").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 5)

    def test_independent_idea_has_own_branches_collapse_and_deletion(self):
        id = self.independent_idea()
        self.context_menu(id)
        self.page.locator("#menu-add-child").click()
        self.label("Right child")
        self.select(id)
        self.page.locator("#add-child").click()
        self.label("Left child")
        left = self.page.locator("#outline").input_value()
        self.page.locator("#add-sibling").click()
        self.label("Left sibling")
        self.select(left)
        self.page.locator("#add-child").click()
        self.label("Left grandchild")
        data = self.model()
        for text in ["Left child", "Left sibling", "Left grandchild"]:
            self.assertEqual(next(node for node in data["nodes"] if node["text"] == text)["side"], "left")
        self.page.locator(f'[data-node="{id}"]').dblclick()
        self.assertEqual(self.page.locator("[data-node]").count(), 5)
        self.drag(id, -25, -30)
        self.page.locator(f'[data-expand="{id}"]').click()
        self.assertEqual(self.page.locator("[data-node]").count(), 9)
        self.context_menu(id)
        self.assertFalse(self.page.locator("#menu-remove").is_disabled())
        self.page.locator("#menu-remove").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 4)
        self.assertEqual(self.page.locator("#outline").input_value(), "root")
        self.page.locator("#undo").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 9)
        self.page.locator(f'[data-node="{id}"]').focus()
        self.page.keyboard.press("Delete")
        self.assertEqual(self.page.locator("[data-node]").count(), 4)

    def test_independent_idea_round_trip_exports_layout_and_reconnection(self):
        id = self.independent_idea()
        position = self.position(id)
        self.page.locator("#add-child").click()
        self.label("Independent task")
        project = self.save()
        expected = json.loads(project.read_text(encoding="utf-8"))
        svg = ET.fromstring(self.save("svg-export").read_text(encoding="utf-8"))
        self.assertIn("Independent idea", "".join(svg.itertext()))
        self.assertIn("Independent task", "".join(svg.itertext()))
        self.assertEqual(len(svg.findall("{http://www.w3.org/2000/svg}path")), 4)
        self.page.locator("#new").click()
        self.page.locator("#file").set_input_files(project)
        self.page.locator("#replace").click()
        self.assertEqual(self.model(), expected)
        self.assertEqual(self.position(id), position)
        self.page.locator("#auto-layout").click()
        self.assertTrue(self.page.locator("[data-node]").evaluate_all("""nodes => !nodes.some((a,i) =>
          nodes.slice(i+1).some(b => {
            const x=a.getBoundingClientRect(), y=b.getBoundingClientRect();
            return x.left<y.right && x.right>y.left && x.top<y.bottom && x.bottom>y.top;
          }))"""))
        self.page.locator("#undo").click()
        self.assertEqual(self.position(id), position)
        self.select(id)
        self.page.locator("#parent").select_option("branch-1")
        self.page.locator("#move").click()
        data = self.model()
        self.assertEqual(next(node for node in data["nodes"] if node["id"] == id)["parent"], "branch-1")
        self.assertEqual(len([node for node in data["nodes"] if node["parent"] is None]), 1)

    def test_empty_space_menu_keyboard_dismissal_and_node_menu_switching(self):
        self.empty_context_menu()
        self.page.keyboard.press("Escape")
        self.assertTrue(self.page.locator("#map").evaluate("e => document.activeElement === e"))
        self.page.keyboard.press("Shift+F10")
        self.assertTrue(self.page.locator("#menu-new-idea").is_visible())
        self.page.keyboard.press("Tab")
        self.assertTrue(self.page.locator("#node-menu").is_hidden())
        self.context_menu("root")
        self.assertTrue(self.page.locator("#menu-new-idea").is_hidden())
        self.assertTrue(self.page.locator("#menu-add-child").is_visible())
        self.assertTrue(self.page.locator("#menu-remove").is_disabled())

    def test_context_menu_adds_children_and_siblings_to_clicked_idea(self):
        self.context_menu("branch-1")
        self.assertEqual(self.page.locator("#outline").input_value(), "branch-1")
        self.assertTrue(self.page.locator("#undo").is_disabled())
        self.assertTrue(self.page.locator("#menu-collapse").is_disabled())
        self.page.locator("#menu-add-child").click()
        self.assertTrue(self.page.locator("#node-menu").is_hidden())
        self.assertTrue(self.page.locator("[data-inline-editor]").evaluate("element => document.activeElement === element"))
        self.label("A new child")
        child = self.page.locator("#outline").input_value()
        self.context_menu(child)
        self.page.locator("#menu-add-sibling").click()
        self.label("A new sibling")
        data = self.model()
        for text in ["A new child", "A new sibling"]:
            self.assertEqual(next(node for node in data["nodes"] if node["text"] == text)["parent"], "branch-1")
        self.context_menu("branch-1")
        self.page.locator("#menu-collapse").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 4)
        self.context_menu("branch-1")
        self.assertEqual(self.page.locator("#menu-collapse").text_content(), "Expand branch")
        self.page.locator("#menu-collapse").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 6)

    def test_context_menu_edit_reorder_delete_and_undo(self):
        self.context_menu("branch-0")
        self.page.locator("#menu-edit").click()
        editor = self.page.locator("[data-inline-editor]")
        self.assertEqual(editor.input_value(), "Ideas to explore")
        self.assertEqual(editor.evaluate("e => e.closest('[data-node]').dataset.node"), "branch-0")
        self.assertTrue(editor.evaluate("e => document.activeElement === e"))
        editor.fill("Mouse-first idea")
        editor.press("Enter")
        self.context_menu("branch-0")
        self.page.locator("#menu-move-down").click()
        right = [node["id"] for node in self.model()["nodes"] if node["parent"] == "root" and node["side"] == "right"]
        self.assertEqual(right, ["branch-2", "branch-0"])
        self.context_menu("branch-0")
        self.page.locator("#menu-remove").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 3)
        self.assertTrue(self.page.locator("#node-menu").is_hidden())
        self.page.locator("#undo").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 4)
        self.assertEqual(self.page.locator('[data-node="branch-0"]').get_attribute("aria-label"), "Mouse-first idea")

    def test_edit_existing_collapsed_bubble_in_place_cancel_history_and_autosave(self):
        original = "A longer central idea that wraps across several lines in the bubble"
        self.label(original)
        self.page.locator('[data-node="root"]').dblclick()
        self.context_menu("root")
        self.page.locator("#menu-edit").click()
        editor = self.page.locator("[data-inline-editor]")
        self.assertEqual(editor.input_value(), original)
        editor.fill("Discard this edit")
        editor.press("Escape")
        self.assertEqual(self.page.locator('[data-node="root"]').get_attribute("aria-label"), original)
        self.page.locator("#undo").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 4)
        self.page.locator("#redo").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 1)
        self.page.locator('[data-node="root"]').focus()
        self.page.keyboard.press("F2")
        self.assertTrue(editor.evaluate("e => document.activeElement === e"))
        editor.fill("Updated central idea")
        editor.press("Enter")
        self.assertEqual(self.page.locator("[data-node]").count(), 1)
        self.assertEqual(self.workspace()["map"]["nodes"][0]["text"], "Updated central idea")
        self.page.locator("#undo").click()
        self.assertEqual(self.page.locator('[data-node="root"]').get_attribute("aria-label"), original)
        self.page.locator("#redo").click()
        self.page.reload()
        self.assertEqual(self.page.locator('[data-node="root"]').get_attribute("aria-label"), "Updated central idea")
        self.assertEqual(self.page.locator("[data-node]").count(), 1)
        self.page.locator('[data-expand="root"]').click()
        self.assertEqual(self.page.locator("[data-node]").count(), 4)

    def test_context_menu_keyboard_root_guards_and_escape(self):
        self.context_menu("root")
        for action in ["add-sibling", "remove", "move-up", "move-down", "flip"]:
            self.assertTrue(self.page.locator(f"#menu-{action}").is_disabled())
        self.page.keyboard.press("Escape")
        self.assertTrue(self.page.locator("#node-menu").is_hidden())
        self.assertTrue(self.page.locator('[data-node="root"]').evaluate("element => document.activeElement === element"))
        self.page.keyboard.press("Shift+F10")
        self.assertTrue(self.page.locator("#node-menu").is_visible())
        self.page.keyboard.press("ArrowDown")
        self.assertTrue(self.page.locator("#menu-edit").evaluate("element => document.activeElement === element"))
        self.page.keyboard.press("End")
        self.assertTrue(self.page.locator("#menu-collapse").evaluate("element => document.activeElement === element"))
        self.page.keyboard.press("Enter")
        self.assertTrue(self.page.locator("#node-menu").is_hidden())
        self.assertEqual(self.page.locator("[data-node]").count(), 1)
        self.page.locator("#undo").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 4)

    def test_context_menu_fits_viewport_and_dismisses_without_breaking_drag(self):
        self.page.set_viewport_size({"width": 375, "height": 800})
        self.page.locator("#fit").click()
        self.page.locator('[data-node="branch-0"]').evaluate("""element => element.dispatchEvent(
          new MouseEvent('contextmenu', {bubbles:true, cancelable:true, clientX:373, clientY:798, button:2})
        )""")
        box = self.page.locator("#node-menu").bounding_box()
        self.assertGreaterEqual(box["x"], 8)
        self.assertGreaterEqual(box["y"], 8)
        self.assertLessEqual(box["x"] + box["width"], 367)
        self.assertLessEqual(box["y"] + box["height"], 792)
        self.page.keyboard.press("Tab")
        self.assertTrue(self.page.locator("#node-menu").is_hidden())
        self.context_menu("branch-0")
        self.page.evaluate("window.scrollBy(0, 40)")
        self.page.wait_for_function("document.querySelector('#node-menu').hidden")
        self.page.set_viewport_size({"width": 1280, "height": 900})
        self.page.locator("#fit").click()
        self.context_menu("branch-0")
        self.page.locator("#fit").click()
        self.assertTrue(self.page.locator("#node-menu").is_hidden())
        before = self.position("branch-0")
        self.drag("branch-0", -25, 30)
        self.assertTrue(self.page.locator("#node-menu").is_hidden())
        self.assertNotEqual(before, self.position("branch-0"))
        self.assertTrue(self.page.locator("#error").is_hidden())

    def test_collapsed_root_number_expands_and_can_be_undone(self):
        self.page.locator("#collapse").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 1)
        self.page.locator('[data-expand="root"]').click()
        self.assertEqual(self.page.locator("[data-node]").count(), 4)
        self.assertEqual(self.page.locator('[data-node="root"]').get_attribute("aria-expanded"), "true")
        self.assertTrue(self.page.locator('[data-node="root"]').evaluate("element => document.activeElement === element"))
        self.assertFalse(any("position" in node for node in self.model()["nodes"]))
        self.page.locator("#undo").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 1)
        self.page.locator("#redo").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 4)

    def test_collapsed_branch_number_expands_clicked_branch_and_keeps_nested_collapse(self):
        self.select("branch-0")
        self.page.locator("#add-child").click()
        self.label("Child")
        child = self.page.locator("#outline").input_value()
        self.page.locator("#add-child").click()
        self.label("Grandchild")
        self.select(child)
        self.page.locator("#collapse").click()
        self.select("branch-0")
        self.page.locator("#collapse").click()
        self.drag("branch-0", -25, 30)
        self.assertEqual(self.page.locator("[data-node]").count(), 4)
        position = self.position("branch-0")
        self.select("branch-1")
        self.page.locator('[data-expand="branch-0"]').click()
        self.assertEqual(self.page.locator("#outline").input_value(), "branch-0")
        self.assertEqual(self.page.locator("[data-node]").count(), 5)
        self.assertEqual(self.page.locator(f'[data-expand="{child}"]').count(), 1)
        self.assertEqual(self.page.locator('[data-expand="branch-0"]').count(), 0)
        self.assertEqual(self.position("branch-0"), position)

    def test_edit_keyboard_collapse_delete_and_undo(self):
        self.label("A launch plan")
        self.assertEqual(self.page.locator("#save-state").text_content(), "SAVED IN THIS BROWSER")
        self.page.locator('[data-node="root"]').focus()
        self.page.keyboard.press("Tab")
        self.label("Research")
        research = self.page.locator("#outline").input_value()
        self.page.keyboard.press("Tab")
        self.label("Interview customers")
        self.assertEqual(self.page.locator("[data-node]").count(), 6)
        self.page.keyboard.press("ArrowLeft")
        self.assertEqual(self.page.locator("#outline").input_value(), research)
        self.page.keyboard.press("Space")
        self.assertEqual(self.page.locator("[data-node]").count(), 5)
        self.assertEqual(len(self.model()["nodes"]), 6)
        self.page.locator("#expand-all").click()
        self.page.locator("[data-node]").filter(has_text="Interview customers").click()
        self.page.keyboard.press("Delete")
        self.assertEqual(self.page.locator("[data-node]").count(), 5)
        self.page.keyboard.press("Control+z")
        self.assertEqual(self.page.locator("[data-node]").count(), 6)
        self.page.keyboard.press("Control+Shift+z")
        self.assertEqual(self.page.locator("[data-node]").count(), 5)

    def test_double_click_root_collapses_and_undo_restores(self):
        self.page.locator('[data-node="root"]').dblclick()
        self.assertEqual(self.page.locator("[data-node]").count(), 1)
        self.assertEqual(self.page.locator('[data-node="root"]').get_attribute("aria-expanded"), "false")
        self.assertTrue(self.page.locator('[data-node="root"]').evaluate("element => document.activeElement === element"))
        self.page.locator('[data-node="root"]').dblclick()
        self.assertEqual(self.page.locator("[data-node]").count(), 1)
        self.page.locator("#undo").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 4)
        self.page.locator("#redo").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 1)
        self.page.locator('[data-expand="root"]').click()
        self.assertEqual(self.page.locator("[data-node]").count(), 4)

    def test_double_click_branch_collapses_clicked_subtree_without_moving_it(self):
        self.select("branch-0")
        self.page.locator("#add-child").click()
        self.label("Child")
        self.page.locator("#add-child").click()
        self.label("Grandchild")
        self.drag("branch-0", -25, 30)
        position = self.position("branch-0")
        self.select("branch-1")
        self.page.locator('[data-node="branch-0"]').dblclick()
        self.assertEqual(self.page.locator("#outline").input_value(), "branch-0")
        self.assertEqual(self.page.locator("[data-node]").count(), 4)
        self.assertEqual(self.position("branch-0"), position)
        data = self.model()
        self.assertEqual(len(data["nodes"]), 6)
        self.assertTrue(next(node for node in data["nodes"] if node["id"] == "branch-0")["collapsed"])
        self.page.locator("#undo").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 6)
        self.assertEqual(self.position("branch-0"), position)

    def test_free_drag_double_click_pan_and_zoom(self):
        self.page.locator("#map").scroll_into_view_if_needed()
        source = self.page.locator('[data-node="branch-0"]')
        target = self.page.locator('[data-node="branch-1"]')
        a = source.bounding_box()
        b = target.bounding_box()
        self.page.mouse.move(a["x"] + a["width"] / 2, a["y"] + a["height"] / 2)
        self.page.mouse.down()
        self.page.mouse.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2, steps=12)
        self.page.mouse.up()
        data = self.model()
        moved = next(node for node in data["nodes"] if node["id"] == "branch-0")
        self.assertEqual(moved["parent"], "root")
        self.assertAlmostEqual(moved["position"]["x"], self.position("branch-1")["x"], delta=1)
        self.assertAlmostEqual(moved["position"]["y"], self.position("branch-1")["y"], delta=1)
        self.assertEqual(self.page.locator("#outline").input_value(), "branch-0")
        self.page.locator("#fit").click()
        self.page.locator('[data-node="branch-0"]').dblclick()
        editor = self.page.locator("[data-inline-editor]")
        self.assertTrue(editor.evaluate("element => document.activeElement === element"))
        editor.fill("Moved idea")
        editor.press("Enter")
        before = self.page.locator("#viewport").get_attribute("transform")
        bounds = self.page.locator("#map").bounding_box()
        self.page.mouse.move(bounds["x"] + 15, bounds["y"] + 15)
        self.page.mouse.down()
        self.page.mouse.move(bounds["x"] + 60, bounds["y"] + 60, steps=5)
        self.page.mouse.up()
        self.assertNotEqual(before, self.page.locator("#viewport").get_attribute("transform"))
        before = self.page.locator("#zoom").text_content()
        self.page.locator("#zoom-in").click()
        self.assertNotEqual(before, self.page.locator("#zoom").text_content())

    def test_drag_moves_children_live_and_escape_cancels_without_history(self):
        self.select("branch-0")
        self.page.locator("#add-child").click()
        self.label("A child idea")
        child = self.page.locator("#outline").input_value()
        self.page.locator("#fit").click()
        self.drag(child, -40, 35)
        child_before = self.position(child)
        parent_before = self.position("branch-0")
        other_before = self.position("branch-2")
        scale = self.page.locator("#viewport").evaluate("element => element.transform.baseVal.consolidate().matrix.a")
        edge_before = self.page.locator('[data-edge-child="branch-0"]').get_attribute("d")
        self.drag("branch-0", -60, 75, release=False)
        self.assertAlmostEqual(self.position(child)["x"] - child_before["x"], -60 / scale, delta=.01)
        self.assertAlmostEqual(self.position(child)["y"] - child_before["y"], 75 / scale, delta=.01)
        self.assertNotEqual(edge_before, self.page.locator('[data-edge-child="branch-0"]').get_attribute("d"))
        self.assertEqual(self.position("branch-2"), other_before)
        self.page.mouse.up()
        parent_moved = self.position("branch-0")
        data = self.model()
        self.assertEqual(next(node for node in data["nodes"] if node["id"] == child)["parent"], "branch-0")
        self.drag("branch-0", 30, -40, release=False)
        self.page.keyboard.press("Escape")
        self.page.mouse.up()
        self.assertEqual(self.position("branch-0"), parent_moved)
        self.assertEqual(self.model(), data)
        self.page.locator("#undo").click()
        self.assertEqual(self.position("branch-0"), parent_before)
        self.assertEqual(self.position(child), child_before)
        self.page.locator("#redo").click()
        self.assertEqual(self.position("branch-0"), parent_moved)

    def test_manual_positions_persist_in_files_and_reset_can_be_undone(self):
        self.drag("branch-0", -45, 80)
        position = self.position("branch-0")
        project = self.save()
        data = json.loads(project.read_text(encoding="utf-8"))
        self.assertAlmostEqual(next(node for node in data["nodes"] if node["id"] == "branch-0")["position"]["x"], position["x"], delta=.01)
        svg = ET.fromstring(self.save("svg-export").read_text(encoding="utf-8"))
        group = next(group for group in svg.findall("{http://www.w3.org/2000/svg}g")
                     if "".join(group.itertext()) == "Ideas to explore")
        self.assertEqual(group.attrib["transform"], self.page.locator('[data-node="branch-0"]').get_attribute("transform"))
        self.page.locator("#new").click()
        self.page.locator("#file").set_input_files(project)
        self.page.locator("#replace").click()
        self.assertEqual(self.position("branch-0"), position)
        self.page.locator("#auto-layout").click()
        self.assertNotEqual(self.position("branch-0"), position)
        self.assertFalse(any("position" in node for node in self.model()["nodes"]))
        self.page.locator("#undo").click()
        self.assertEqual(self.position("branch-0"), position)

    def test_json_round_trip_and_safe_image_exports(self):
        text = 'Plan <script>alert("no")</script> & ideas'
        self.label(text)
        project = self.save()
        svg_file = self.save("svg-export")
        svg = ET.fromstring(svg_file.read_text(encoding="utf-8"))
        self.assertEqual(svg.tag, "{http://www.w3.org/2000/svg}svg")
        self.assertFalse(any(element.tag.endswith("script") for element in svg.iter()))
        self.assertIn(text, "".join(svg.itertext()))
        image_file = self.save("png-export")
        with Image.open(image_file) as image:
            self.assertGreater(image.width, 500)
            self.assertGreater(image.height, 150)
            self.assertEqual(image.convert("RGB").getpixel((0, 0)), (255, 255, 255))
            self.assertGreater(len(image.getcolors(image.width * image.height)), 10)
        self.page.locator("#new").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 1)
        self.page.locator("#file").set_input_files(project)
        self.page.locator("#replace").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 4)
        self.assertEqual(self.page.locator("#label").input_value(), text)
        self.assertEqual(self.page.locator("#save-state").text_content(), "SAVED IN THIS BROWSER")

    def test_pdf_matches_png_with_unicode_positions_and_collapsed_branches(self):
        name = "Caf\u00e9 \u65e5\u672c\u8a9e / project"
        self.page.locator("#map-title").click()
        editor = self.page.locator("[data-map-name-editor]")
        editor.fill(name)
        editor.press("Enter")
        self.label("Caf\u00e9 & \u65e5\u672c\u8a9e")
        self.page.locator("#color").fill("#123abc")
        self.page.locator("#color").dispatch_event("change")
        self.select("branch-0")
        self.page.locator("#add-child").click()
        self.label("Hidden until expanded")
        self.select("branch-0")
        self.page.locator("#collapse").click()
        self.drag("branch-0", -25, 30)
        with Image.open(self.save("png-export")) as png:
            expected = png.convert("RGB")
        self.page.locator("#zoom-in").click()
        self.page.locator("#map").scroll_into_view_if_needed()
        bounds = self.page.locator("#map").bounding_box()
        self.page.mouse.move(bounds["x"] + 12, bounds["y"] + 12)
        self.page.mouse.down()
        self.page.mouse.move(bounds["x"] + 52, bounds["y"] + 62, steps=5)
        self.page.mouse.up()
        before = self.workspace()
        output = self.save("pdf-export")
        self.assertEqual(output.name, name.replace("/", "-") + ".pdf")
        pdf, image = self.pdf_image(output, landscape=True)
        self.assertEqual(pdf.metadata.title, name)
        self.assertEqual(image.size, expected.size)
        self.assertEqual(image.tobytes(), expected.tobytes())
        self.assertEqual(self.workspace()["map"], before["map"])
        self.assertEqual(self.workspace()["savedDocument"], before["savedDocument"])

    def test_pdf_fits_tall_independent_ideas_and_limits_raster_size(self):
        model = self.workspace()["map"]
        model["version"] = 2
        model["nodes"] = [
            dict(model["nodes"][0], id="root", text="Top", position={"x": 0, "y": -9000}),
            dict(model["nodes"][0], id="bottom", text="Bottom", position={"x": 0, "y": 9000}),
        ]
        project = self.dir / "tall-map.json"
        project.write_text(json.dumps(model), encoding="utf-8")
        self.page.locator("#file").set_input_files(project)
        self.page.wait_for_function("document.querySelectorAll('[data-node]').length === 2")
        _, image = self.pdf_image(self.save("pdf-export"), landscape=False)
        self.assertEqual(image.height, 8192)
        self.assertLessEqual(image.width, 8192)
        self.assertLessEqual(image.width * image.height, 16000000)
        content = ImageChops.difference(image, Image.new("RGB", image.size, "white")).getbbox()
        self.assertIsNotNone(content)
        self.assertLess(content[1], image.height * .1)
        self.assertGreater(content[3], image.height * .9)

    def test_pdf_failure_keeps_map_and_export_baseline_and_allows_retry(self):
        self.label("Changes without an editable backup")
        before = self.workspace()
        downloads = []
        self.page.on("download", lambda download: downloads.append(download))
        self.page.evaluate("""async () => {
          await import('./vendor/pdf-lib.min.js?v=1.17.1');
          window.originalPdfSave = PDFLib.PDFDocument.prototype.save;
          PDFLib.PDFDocument.prototype.save = () => new Promise((resolve, reject) => {
            window.rejectPdfSave = reject;
          });
        }""")
        self.page.locator("#pdf-export").click()
        self.page.wait_for_function("typeof window.rejectPdfSave === 'function'")
        for control in ["pdf-export", "png-export", "library-new"]:
            self.assertTrue(self.page.locator(f"#{control}").is_disabled())
        self.page.evaluate("window.rejectPdfSave(new Error('PDF generation failed for this test.'))")
        self.page.locator("#error").wait_for(state="visible")
        self.assertIn("PDF generation failed", self.page.locator("#error").text_content())
        for control in ["pdf-export", "png-export", "library-new"]:
            self.assertFalse(self.page.locator(f"#{control}").is_disabled())
        self.assertEqual(downloads, [])
        self.assertEqual(self.workspace()["map"], before["map"])
        self.assertEqual(self.workspace()["savedDocument"], before["savedDocument"])
        self.page.evaluate("() => { PDFLib.PDFDocument.prototype.save = window.originalPdfSave; }")
        self.pdf_image(self.save("pdf-export"), landscape=True)
        self.assertTrue(self.page.locator("#error").is_hidden())
        self.assertEqual(len(downloads), 1)
        self.assertEqual(self.workspace()["savedDocument"], before["savedDocument"])

    def test_invalid_import_and_replacement_confirmation(self):
        replacement = self.workspace()["map"]
        replacement["nodes"] = replacement["nodes"][:1]
        project = self.dir / "valid-replacement.json"
        project.write_text(json.dumps(replacement), encoding="utf-8")
        self.label("Keep these ideas")
        broken = self.dir / "broken.json"
        broken.write_text("{bad json", encoding="utf-8")
        self.page.locator("#file").set_input_files(broken)
        self.page.wait_for_function("!document.querySelector('#file').disabled && !document.querySelector('#error').hidden")
        self.assertIn("not valid JSON", self.page.locator("#error").text_content())
        self.assertEqual(self.page.locator("#label").input_value(), "Keep these ideas")
        self.page.locator("#file").set_input_files(project)
        self.page.locator("#replace-dialog").wait_for(state="visible")
        self.page.locator("#keep").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 4)
        self.page.locator("#file").set_input_files(project)
        self.page.locator("#replace").click()
        self.assertEqual(self.page.locator("[data-node]").count(), 1)
        self.page.locator("#undo").click()
        self.assertEqual(self.page.locator("#label").input_value(), "Keep these ideas")

    def test_parent_move_reorder_colors_and_mobile(self):
        self.select("branch-2")
        self.page.locator("#move-up").click()
        self.page.locator("#color").fill("#9868a8")
        self.page.locator("#color").dispatch_event("change")
        data = self.model()
        right = [node["id"] for node in data["nodes"] if node["parent"] == "root" and node["side"] == "right"]
        self.assertEqual(right, ["branch-2", "branch-0"])
        self.assertEqual(next(node for node in data["nodes"] if node["id"] == "branch-2")["color"], "#9868a8")
        self.page.locator("#flip").click()
        self.page.locator("#parent").select_option("branch-0")
        self.page.locator("#move").click()
        data = self.model()
        self.assertEqual(next(node for node in data["nodes"] if node["id"] == "branch-2")["parent"], "branch-0")
        self.page.set_viewport_size({"width": 375, "height": 800})
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        self.assertTrue(self.page.locator("#map").is_visible())

    def test_model_rejects_cycles_and_preserves_subtrees(self):
        result = self.page.evaluate("""async () => {
          const m = await import('./map-model.js');
          let map = m.addIdea(m.newMap(true), 'branch-0', 'child');
          map = m.addIdea(map, 'child', 'grandchild');
          const errors = [];
          for (const invalid of [
            {...map, nodes: map.nodes.map(n => n.id === 'branch-0' ? {...n, parent:'grandchild'} : n)},
            {...map, nodes: [...map.nodes, map.nodes[1]]},
            {...map, nodes: map.nodes.map(n => n.id === 'child' ? {...n, parent:'missing'} : n)},
          ]) { try { m.validateMap(invalid); } catch (e) { errors.push(e.message); } }
          let cycleRejected = false;
          try { m.moveBranch(map, 'branch-0', 'grandchild'); } catch { cycleRejected = true; }
          const moved = m.moveBranch(map, 'child', 'branch-1');
          const removed = m.removeBranch(moved, 'child');
          const graph = m.layoutMap(map);
          const overlap = graph.nodes.some((a,i) => graph.nodes.slice(i+1).some(b =>
            Math.abs(a.x-b.x) < (a.width+b.width)/2 && Math.abs(a.y-b.y) < (a.height+b.height)/2));
          return { errors, cycleRejected, overlap,
            movedParent: moved.nodes.find(n => n.id === 'grandchild').parent,
            remaining: removed.nodes.map(n => n.id), original: map.nodes.length };
        }""")
        self.assertEqual(len(result["errors"]), 3)
        self.assertTrue(result["cycleRejected"])
        self.assertFalse(result["overlap"])
        self.assertEqual(result["movedParent"], "child")
        self.assertNotIn("child", result["remaining"])
        self.assertNotIn("grandchild", result["remaining"])
        self.assertEqual(result["original"], 6)

    def test_model_independent_roots_layout_safety_and_legacy_compatibility(self):
        result = self.page.evaluate("""async () => {
          const m = await import('./map-model.js');
          const legacy = m.newMap(true);
          let map = m.addIndependentIdea(legacy, 'separate', {x:700,y:350});
          map = m.addIdea(map, 'separate', 'right');
          map = m.addIdea(map, 'separate', 'left');
          map = m.addIdea(map, 'left', 'grandchild');
          const graph = m.layoutMap(map);
          const failures = [];
          for (const action of [
            () => m.validateMap({...map,version:1}),
            () => m.validateMap({...map,nodes:map.nodes.map(n => n.parent===null?{...n,parent:'missing'}:n)}),
            () => m.moveBranch(map,'separate','grandchild'),
            () => m.moveBranch(map,'root','separate'),
            () => m.removeBranch(map,'root'),
            () => m.addIndependentIdea(map,'invalid',{x:100001,y:0}),
            () => m.addIndependentIdea({...legacy,nodes:[legacy.nodes[0],
              ...Array.from({length:499},(_,i)=>({...legacy.nodes[1],id:`n${i}`}))]},'too-many',{x:0,y:0}),
          ]) { try { action(); } catch(e) { failures.push(e.message); } }
          const removed = m.removeBranch(map,'separate');
          const connected = m.moveBranch(map,'separate','branch-0');
          return {failures, nodes:graph.nodes.length, edges:graph.edges.length,
            position:graph.nodes.find(n=>n.id==='separate'),
            side:m.branchSide(map,'grandchild'),
            removed:removed.nodes.map(n=>n.id),
            connected:connected.nodes.find(n=>n.id==='separate').parent,
            legacyPreserved:JSON.stringify(m.validateMap(legacy))===JSON.stringify(legacy)};
        }""")
        self.assertEqual(len(result["failures"]), 7)
        self.assertEqual((result["nodes"], result["edges"]), (8, 6))
        self.assertEqual((result["position"]["x"], result["position"]["y"]), (700, 350))
        self.assertEqual(result["side"], "left")
        self.assertEqual(result["removed"], ["root", "branch-0", "branch-1", "branch-2"])
        self.assertEqual(result["connected"], "branch-0")
        self.assertTrue(result["legacyPreserved"])

    def test_long_labels_fit_and_empty_drafts_do_not_replace_ideas(self):
        self.label("W" * 160)
        widths = self.page.locator('[data-node="root"] tspan').evaluate_all(
            "lines => lines.map(line => line.getComputedTextLength())"
        )
        self.assertTrue(all(width <= 173 for width in widths), widths)
        self.page.locator("#label").fill("")
        self.page.locator("#label").press("Enter")
        self.assertTrue(self.page.locator("#error").is_visible())
        self.page.locator("#label").press("Escape")
        self.assertEqual(self.page.locator("#label").input_value(), "W" * 160)

    def test_model_position_validation_hidden_children_and_legacy_maps(self):
        result = self.page.evaluate("""async () => {
          const m = await import('./map-model.js');
          const legacy = m.newMap(true);
          let map = m.addIdea(legacy, 'branch-0', 'child');
          map = {...map, nodes: map.nodes.map(n => n.id === 'child' ? {...n, position:{x:600,y:100}} :
            n.id === 'branch-0' ? {...n, collapsed:true} : n)};
          const graph = m.layoutMap(map);
          const parent = graph.nodes.find(n => n.id === 'branch-0');
          const moved = m.positionBranch(map, 'branch-0', parent.x+50, parent.y+80, graph);
          const reparented = m.moveBranch(moved, 'branch-0', 'branch-1');
          let invalid = 0;
          for (const position of [null, {x:NaN,y:0}, {x:'1',y:0}, {x:100001,y:0}]) {
            try { m.validateMap({...legacy, nodes:legacy.nodes.map(n=>n.id==='root'?{...n,position}:n)}); }
            catch { invalid++; }
          }
          return {legacyPreserved:JSON.stringify(m.validateMap(legacy))===JSON.stringify(legacy),
            hiddenChild:moved.nodes.find(n=>n.id==='child').position,
            reset:!reparented.nodes.some(n=>n.position), invalid};
        }""")
        self.assertTrue(result["legacyPreserved"])
        self.assertEqual(result["hiddenChild"], {"x": 650, "y": 180})
        self.assertTrue(result["reset"])
        self.assertEqual(result["invalid"], 4)


if __name__ == "__main__":
    unittest.main()
