"use strict";
// Decode a local crop. Neither the image nor the cryptographic suffix is sent to the server.
importScripts("zxing-reader.js");

const decoder = ZXingWASM.prepareZXingModule({
  overrides: {locateFile: () => new URL("zxing-reader.wasm", self.location.href).href},
  fireImmediately: true
});
function identifier(bytes) {
  if (bytes.length > 100) return null;
  const text = String.fromCharCode(...bytes).replace(/^(?:\]d2)?\x1d?/i, "");
  const parts = /^(01(\d{14})21[!-~]{6})(?:\x1d?93[!-~]{4}|\x1d?91[!-~]{4}\x1d?92[!-~]{44})?$/.exec(text);
  if (!parts) return null;
  const check = Array.from(parts[2]).reduce((sum, d, i) => sum + Number(d) * (i % 2 ? 1 : 3), 0);
  return check % 10 ? null : parts[1];
}
async function decode(image) {
  await decoder;
  const results = await ZXingWASM.readBarcodes(image, {
    formats: ["DataMatrix"], textMode: "Plain", tryHarder: true,
    tryRotate: true, tryInvert: true, maxNumberOfSymbols: 2
  });
  const found = results.filter(r => r.isValid && r.format === "DataMatrix");
  if (!found.length) return {status: "empty"};
  if (found.length > 1) return {status: "multiple"};
  const raw = identifier(found[0].bytes);
  return raw ? {status: "ok", raw} : {status: "unsupported"};
}
self.onmessage = async ({data}) => {
  try {
    self.postMessage(await decode(data));
  } catch {
    self.postMessage({status: "failure"});
  }
};
decoder.then(() => self.postMessage({status: "ready"}), () => self.postMessage({status: "failure"}));
