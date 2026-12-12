// Run against the same worker, local JS and WASM that ship in the container.
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const dir = process.argv[2] || path.join(__dirname, "mobile");
const fixtures = {
  "short": [
    "000000000000000000000000000000000000000000000000000000000000000000",
    "010101010101010101010101010101010101010101010101010101010101010100",
    "011001100010001111000110000101101101000101100100111001100001100010",
    "010001001110010001010000011010010101011100100110011010100110100100",
    "010110001101101011010110110101101100110001011111110101000110001110",
    "010101100100011101000111101001000101111110101010011110110001011100",
    "011000000111101011010011010100011101110111000010110111110111000010",
    "011010001101101001110111000100010110001110010001010100000111000100",
    "011111111111111111111111111111111111111111111111111111111111111110",
    "000000000000000000000000000000000000000000000000000000000000000000"
  ],
  "long": [
    "0000000000000000000000000000000000000000000000",
    "0101010101010101010101010101010101010101010100",
    "0110011000000100000100110100010001001101101110",
    "0100010011110000111000010000100000000101010100",
    "0101100010110100000001110100000101110100111110",
    "0101011001000010101010010010101000000110111100",
    "0110001011110101000100110100010001001110100010",
    "0110101000011010000000011000000001110011111100",
    "0100100011101100010100110001011100011100011010",
    "0101101001001010100010011010001101000001011000",
    "0110001011011111000100110100000100100001010110",
    "0110011110100000001000010000110110111010111100",
    "0101101101011101000001110101010101000101101110",
    "0101010110001000101110010001000000111010010100",
    "0110001101110001000111111101010000111100100110",
    "0100110110000010000110010011000110000000111100",
    "0111001101010000010111111010011111011100101010",
    "0101011010001010011111010010010000110010101000",
    "0100110100010000110000110011001110001000000110",
    "0100110000000010011010011010101010000010010000",
    "0111111111111111111111111111111111111111111110",
    "0000000000000000000000000000000000000000000000"
  ],
  "gs1": [
    "0000000000000000000000",
    "0101010101010101010100",
    "0110110000010010111110",
    "0100011010000110111000",
    "0101100001011101110010",
    "0111100100011000101100",
    "0100100001001101000110",
    "0100111100011100100000",
    "0100101101111111110010",
    "0111010010000100110100",
    "0110111101011101011010",
    "0110000100111000101000",
    "0100111001000000000010",
    "0110101111100010011100",
    "0111000011011110010010",
    "0100100101010100001000",
    "0100010011011010101110",
    "0101100010100011010100",
    "0110000111010111111010",
    "0100010110011101010100",
    "0111111111111111111110",
    "0000000000000000000000"
  ]
};
const here = "https://example.invalid/inventory/";
const outputs = [];
const context = vm.createContext({
  console, URL, WebAssembly, Request, Response, TextDecoder, TextEncoder,
  setTimeout, clearTimeout, performance, Uint8ClampedArray, Uint8Array, ArrayBuffer,
  location: new URL(here + "datamatrix-worker.js"),
  importScripts: name => evaluate(name),
  postMessage: value => outputs.push(value),
  fetch: async url => {
    assert.equal(String(url), here + "zxing-reader.wasm");
    return new Response(fs.readFileSync(path.join(dir, "zxing-reader.wasm")),
                        {headers: {"Content-Type": "application/wasm"}});
  },
});
context.self = context;
function evaluate(file) {
  vm.runInContext(fs.readFileSync(path.join(dir, file), "utf8"), context, {filename: file});
}
function frame(rows, scale=8) {
  const height = rows.length * scale, width = rows[0].length * scale;
  const data = new Uint8ClampedArray(width * height * 4).fill(255);
  for (let y=0;y<height;y++) for (let x=0;x<width;x++) {
    if (rows[Math.floor(y/scale)][Math.floor(x/scale)] === "1") {
      const i=(y*width+x)*4;
      data[i]=data[i+1]=data[i+2]=0;
    }
  }
  return {width, height, data};
}
async function test() {
  evaluate("datamatrix-worker.js");
  await vm.runInContext("decoder",context);
  assert.equal(outputs.shift().status, "ready");
  const expect = {short:"5ABC12",long:"5AB!-3",gs1:"5ABX25"};
  for (const [k,v] of Object.entries(fixtures)) {
    await context.onmessage({data:frame(v)});
    const result = outputs.shift();
    assert.equal(result.status, "ok", k);
    assert.equal(result.raw, "010400638133393121"+expect[k]);
  }
  const both = fixtures.gs1.map(row => row+"000000"+row);
  await context.onmessage({data:frame(both)});
  assert.equal(outputs.shift().status, "multiple");
  await context.onmessage({data:frame(["0000","0000"])});
  assert.equal(outputs.shift().status, "empty");
  for (const invalid of ["123", "0104006381333932215ABC12", "0104006381333931215ABC12other"]) {
    assert.equal(context.identifier(Buffer.from(invalid)), null);
  }
  console.log("Data Matrix reader OK: GS1, short, long, multiple, blank and invalid input.");
}
test().catch(error=>{console.error(error);process.exitCode=1;});
