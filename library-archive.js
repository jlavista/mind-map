import "./vendor/jszip.min.js";

const FORMAT = "justtools-mind-map-library";
const ENTRY_NAME = "library.json";
const MAX_ZIP_BYTES = 25 * 1024 * 1024;
const MAX_CONTENT_BYTES = 50 * 1024 * 1024;
const CRC_TABLE = Uint32Array.from({ length: 256 }, (_, value) => {
  for (let bit = 0; bit < 8; bit++) value = value & 1 ? 0xedb88320 ^ (value >>> 1) : value >>> 1;
  return value;
});

export async function createLibraryZip(library) {
  const content = new TextEncoder().encode(JSON.stringify({ format: FORMAT, ...library }));
  if (content.length > MAX_CONTENT_BYTES) throw new Error("The library exceeds the 50 MB ZIP backup limit. Save individual maps as JSON instead.");
  const zip = new window.JSZip();
  zip.file(ENTRY_NAME, content);
  const blob = await zip.generateAsync({
    type: "blob", compression: "DEFLATE", compressionOptions: { level: 6 },
  });
  if (blob.size > MAX_ZIP_BYTES) throw new Error("The ZIP exceeds the 25 MB file limit. Save individual maps as JSON instead.");
  return blob;
}

function readContent(entry) {
  // The pinned JSZip 3.10.1 bundle keeps the ZIP's size and CRC on _data.
  // Check CRC while streaming; loadAsync's checkCRC32 inflates without a size bound.
  const metadata = entry._data;
  if (!metadata || !Number.isInteger(metadata.crc32) || !Number.isInteger(metadata.uncompressedSize) ||
      metadata.uncompressedSize < 0) throw new Error("The ZIP has invalid library metadata.");
  if (metadata.uncompressedSize > MAX_CONTENT_BYTES) throw new Error("The ZIP expands beyond the 50 MB library limit.");
  return new Promise((resolve, reject) => {
    const stream = entry.internalStream("uint8array");
    const decoder = new TextDecoder("utf-8", { fatal: true });
    const text = [];
    let size = 0, crc = -1, failed = false;
    function fail(error) {
      if (failed) return;
      failed = true;
      stream.pause();
      reject(error);
    }
    stream.on("data", chunk => {
      if (failed) return;
      size += chunk.length;
      if (size > MAX_CONTENT_BYTES) {
        fail(new Error("The ZIP expands beyond the 50 MB library limit."));
        return;
      }
      for (const byte of chunk) crc = (crc >>> 8) ^ CRC_TABLE[(crc ^ byte) & 255];
      try { text.push(decoder.decode(chunk, { stream: true })); }
      catch (error) { fail(new Error(`The ZIP library text is damaged: ${error.message}`)); }
    });
    stream.on("error", fail);
    stream.on("end", () => {
      if (failed) return;
      if (((crc ^ -1) >>> 0) !== (metadata.crc32 >>> 0)) {
        fail(new Error("The ZIP failed its checksum check. Choose an undamaged backup."));
        return;
      }
      try { resolve(text.join("") + decoder.decode()); }
      catch (error) { fail(new Error(`The ZIP library text is damaged: ${error.message}`)); }
    });
    stream.resume();
  });
}

export async function readLibraryZip(file) {
  if (file.size > MAX_ZIP_BYTES) throw new Error("Choose a library ZIP no larger than 25 MB.");
  const zip = await window.JSZip.loadAsync(await file.arrayBuffer());
  const entry = zip.file(ENTRY_NAME);
  if (Object.keys(zip.files).length !== 1 || !entry || entry.unsafeOriginalName !== ENTRY_NAME) {
    throw new Error("Choose a JustTools library ZIP created with Save all maps.");
  }
  const text = await readContent(entry);
  let library;
  try { library = JSON.parse(text); }
  catch (error) {
    if (error instanceof SyntaxError) throw new Error("The ZIP's library.json is not valid JSON.");
    throw error;
  }
  if (!library || library.format !== FORMAT) throw new Error("This ZIP is not a JustTools mind map library backup.");
  return library;
}
