# JustTools / Mind Map

A private, browser-only mind-mapping tool built with HTML, CSS, JavaScript, and SVG. No backend, build step, analytics, or third-party runtime requests. ZIP and PDF support use locally bundled copies of JSZip and pdf-lib.

**Website:** https://jlavista.github.io/mind-map/

**Source:** https://github.com/jlavista/mind-map

Part of [JustTools](https://jlavista.github.io/just-tools/). This repository contains only the standalone application, not anyone's saved maps or library backups.

## Run locally

From this folder:

```powershell
python -m http.server 8003 --bind 127.0.0.1
```

Open http://localhost:8003/. Use a current browser; the JavaScript modules must be served over HTTP, not opened as a `file://` document.

The header displays the app version and changes from `loading...` to `ready` after initialization. App, model, archive helper, and stylesheet URLs carry the same version to avoid reusing assets from an earlier release. For each update, bump the version in the header, asset URLs, module imports, and `APP_VERSION` together.

## Features

- Start with a central idea, add children and siblings, and edit labels and colors.
- Keep multiple mind maps in the right-hand library. Each map has its own renameable folder-like entry, with the current map highlighted. Double-click an entry or click the title below YOUR THINKING SPACE to edit its name directly in that location. Enter, Tab, or clicking elsewhere applies the name; Escape cancels. The Rename map button still opens the sidebar form. Create, select, delete with confirmation, or download the selected map as JSON. These entries are individual maps, not nested folders.
- Choose from 10 preset color swatches, or use Add custom color to apply another color and keep it as a reusable swatch in this browser. The palette highlights the selected idea's color and stays in sync with selection and undo/redo. Custom swatches remain available after reopening the tool or starting another map; JSON exports preserve each idea's color, not the browser's custom palette.
- Newly added ideas, branches, and siblings are named directly inside their bubble. Type immediately; Enter or Tab applies the name, clicking elsewhere also applies it, and Escape cancels the edit without deleting the new bubble. The sidebar stays synchronized, and unfinished text is included in local autosave.
- Edit existing labels in their bubble using right-click > Edit idea, F2, or a double-click on an idea without children. The current name is selected for replacement; Escape keeps the original name. Double-clicking a branch with children still collapses it.
- Right-click empty thinking space and choose New idea to place an independent, unconnected bubble at that point. Each independent idea can have its own branches, be dragged, collapsed, deleted, or connected to another idea using the sidebar. The original central idea stays protected.
- Right-click any bubble for a menu to add a branch or sibling, edit the label, collapse/expand, reorder, change sides, or delete. Actions apply to the clicked bubble, even if a different idea was selected before. Unavailable actions, such as deleting the center, are disabled. The menu closes on outside click, scrolling, Escape, or Tab.
- Automatic left/right branch layout, with multiline labels and curved connections, plus free positioning with the mouse.
- Click a bubble to select it, then drag it anywhere. Its children follow, connections update while dragging, and existing parents do not change, even when dropped on another bubble. Escape cancels a drag; one Undo reverses a completed drag. Manual positions are kept in JSON and image exports.
- Choose a new parent from the sidebar to reconnect a branch. A branch cannot be moved inside itself. Sidebar reparenting, flipping, and reordering return affected branches to automatic placement; other manually positioned branches are kept. Auto layout clears all manual positions and can be undone.
- Reorder siblings, move a main branch to the opposite side, collapse/expand, and delete subtrees. Double-click a branch to collapse it; click its numbered badge to expand it. Double-click an idea without children to edit its label.
- Undo/redo the last 30 idea edits, including branch deletion and imported map replacement. Switching maps clears Undo/Redo so edits never apply to a different document. Library-map deletion cannot be undone.
- Pan, zoom, fit to view, and keyboard navigation. The sidebar outline provides another way to select visible ideas.
- Save and reopen the complete editable map as JSON. Invalid files are rejected without replacing the current map.
- Save every map and folder name together using Save all maps (.zip). Open library ZIP offers Add maps, Replace all maps, or Cancel after validating the complete backup. Positions, collapsed branches, views, selections, unfinished idea labels, and custom colors are included.
- Automatically save the entire library in this browser and reopen the active map next time. Each map keeps its own independent ideas, branches, colors, positions, collapsed states, selected idea, unfinished label text, and pan/zoom. Custom color swatches are shared across the library.
- Export the currently expanded map as SVG, a white-background PNG, or PDF. Expand all before exporting if you want every branch visible. Exports include the complete expanded map, regardless of pan/zoom, and preserve manual positions. PNGs are limited to 8,192 pixels per side and 16 megapixels; larger maps are scaled down.
- Download PDF fits that same rendered image onto one A4 page, choosing portrait or landscape to match the map, with margins and no clipping. PDF preserves Unicode labels and colors, but its text is not selectable/searchable because it embeds an image. It uses the same raster size limits as PNG; very large maps may be small on the page.
- Responsive layout with the canvas first on small screens; pan with one finger and use the zoom buttons.

## Keeping your work

The map library is automatically saved in `localStorage` under `justtools-mind-map.library.v1`. Edits are saved immediately after an action; typing and view changes are debounced by 250 ms and flushed when leaving the page. The library and active map reopen on the same browser profile and site address, including after closing and reopening a tab. No data leaves the device.

An existing single-map save under `justtools-mind-map.workspace.v1` is automatically migrated to one library entry, preserving its map, view, draft, selection, and custom colors. The old key is left untouched as a migration backup; once the library exists, it is the source of truth. This old snapshot is not updated by later edits.

Use the same address consistently: `localhost` and `127.0.0.1`, different ports, and different browsers have separate storage. Private browsing may clear the save when its session closes, and clearing site data removes it. Download ZIP for the complete library, or JSON for an individual map. SVG, PNG, and PDF are visual exports, not editable project files.

The public website does not automatically receive maps from a local preview. To move your own library, use **Save all maps (.zip)** in the old site and **Open library ZIP** on the new site. Choose **Add maps** to keep any maps already saved there. This reads the backup on your device; it does not upload it to GitHub.

The save indicator confirms successful browser saving. Storage failures are shown explicitly; if storage is unavailable or full, keep working and download the library as ZIP or each changed map as JSON. An invalid existing browser library, including an invalid inactive map, is never automatically overwritten. If another tab changes the library, autosaving pauses in the older tab to protect both copies; export a backup before reloading. The browser is asked to warn before leaving when map edits or library changes could not be saved.

New mind map (or Start a new map) creates an empty map without replacing the previous entry. Rename changes the library name, not the central bubble; downloads use the library name as their filename. Deleting a map always asks for confirmation and permanently removes that entry from the current library. Deleting the last map creates and opens an empty replacement.

Save this map downloads only the current map's portable JSON, not the whole library, library names, view settings, or custom palette. Opening a JSON file replaces only the current entry and asks for confirmation if it has unexported changes; other entries are untouched. Undo can restore an imported replacement while the same map stays open. Switching maps or refreshing discards undo/redo history, not saved maps.

Save all maps downloads `mind-map-library.zip`, containing one `library.json` with the `justtools-mind-map-library` format, version 1. This file contains every map and its folder name and workspace settings, the active map, and the shared custom palette. A successful ZIP export marks all included maps as backed up. Undo/redo history is not included.

Open library ZIP accepts backups created by this tool, not arbitrary collections of JSON files. Every map is validated before any library changes. Add maps retains the existing library and palette, assigns fresh library IDs to imported copies, and adds numeric suffixes to colliding names. Replace all maps restores the backup's library and palette exactly after an explicit confirmation; this cannot be undone. Cancel or Escape changes nothing. Both modes open the backup's active map and reset undo/redo. Browser storage failures remain visible; an imported library can still be downloaded if autosave is unavailable.

ZIP files are limited to 25 MB compressed and 50 MB of expanded library data. Size limits are enforced during decompression as well as against ZIP metadata, and the library entry's CRC is checked before JSON parsing. The reader uses JSZip 3.10.1's pinned internal CRC/size metadata to combine checksum validation with bounded streaming; keep this contract covered by the ZIP regression tests when upgrading JSZip.

Files use the `justtools-mind-map` format: an array of nodes with IDs, parent IDs, labels, colors, collapse settings, main-branch sides, and optional `position: {x, y}` coordinates. Version 1 maps remain supported unchanged. Adding an independent idea upgrades the document to version 2, which supports multiple roots (ideas with no parent). The first root is the original central idea. Older copies of this tool cannot open version 2 maps. Auto layout places independent trees below one another when manual positions are cleared. Coordinates must be finite and within +/-100,000 map units. Files are limited to 2 MB, 500 ideas total, and 32 levels below each root to keep layout and imports manageable. Other apps' JSON formats are not supported.

## Keyboard

With the map focused: Tab adds a child; Enter adds a sibling (a child for the center); F2 edits the selected label; Space collapses/expands; Delete or Backspace removes a noncentral branch. Up/down navigate visible ideas, left selects the parent, right selects a child, and Home/End select the first/last visible idea. Shift+Tab leaves the canvas.

Ctrl/Cmd+Z undoes; Ctrl/Cmd+Shift+Z or Ctrl/Cmd+Y redoes, outside text fields. Text fields retain normal text editing. In the label field, Enter applies and returns to the map; Escape cancels the draft.

Shift+F10 or the keyboard Menu key opens the focused bubble's actions. With the background focused, it opens the New idea menu at the center of the canvas. Use up/down or Home/End to navigate enabled items and Enter/Space to activate one. Escape or Tab closes the menu and restores focus.

## Tests

The browser suite uses Python `unittest` and the test-only dependencies listed in `tests\requirements.txt`. From this folder, run:

```powershell
python -m pip install -r .\tests\requirements.txt
python -m unittest discover -s .\tests -v
```

It uses the installed Microsoft Edge on Windows; set `MIND_MAP_TEST_BROWSER` to another Chromium executable if needed. Tests cover tree invariants, keyboard and pointer editing, file round trips, replacement safeguards, SVG/PNG/PDF output, responsive layout, and local-only requests. Temporary maps and downloads are removed after the suite.

The local test server uses a `/mind-map/` prefix to exercise GitHub Pages project paths. To run the same isolated regressions against the public website:

```powershell
$env:MIND_MAP_TEST_URL = 'https://jlavista.github.io/mind-map/'
python -m unittest discover -s .\tests -v
```

## GitHub Pages

Deploy from the `main` branch and **/ (root)** in **Settings > Pages**. Keep the application files, `vendor` assets and their licenses, and `.nojekyll` together. All runtime assets use relative paths. Do not commit exported mind maps, library ZIPs, or browser-profile data.

## Privacy

Map contents stay in memory and this browser's local storage on your device. Files are read with browser APIs and exports use local Blob downloads. There is no upload service, remote font, analytics beacon, clipboard access, or account. GitHub Pages (or your local server) receives ordinary requests for static application assets, not your map contents or backups.

`vendor\jszip.min.js` is the same JSZip 3.10.1 bundle used by PDF Manager, bundled locally under its MIT license (`vendor\jszip-LICENSE.markdown`). PDF export loads the local pdf-lib 1.17.1 bundle (`vendor\pdf-lib.min.js`) only when requested, also copied from PDF Manager with its MIT license (`vendor\pdf-lib-LICENSE.md`). No CDN or package installation is needed to run the app.
