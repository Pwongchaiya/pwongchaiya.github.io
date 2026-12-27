// Runs selftest, build, lint, preview, Lighthouse, text-first, screenshots, keyboard, contrast, still and scene-a, privacy and metadata. Prints one CHECK line per check.
// Privacy also scans the extracted text of PDFs in public/. Metadata scans photo and PDF metadata in public/.
// Stdout: CHECK lines only. Child output: .checks/<name>.log. Reasons: stderr.
import assert from 'node:assert/strict';
import { spawn, spawnSync } from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import ExifReader from 'exifreader';
import { PDFParse } from 'pdf-parse';
import { chromium } from 'playwright';
import { runSceneAChecksAsync, runStillChecksAsync } from './scene-checks.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const CHECKS_DIR = path.join(ROOT, '.checks');
const PORT = 4173;
const PREVIEW_URL = `http://localhost:${PORT}`;
const POLL_EVERY_MS = 500;
const POLL_FOR_MS = 30000;
const TEXT_FIRST_MS = 60000;
const SHOT_MS = 60000;
const SHOT_WIDTHS = [360, 1280];
const SHOT_HEIGHT = 800;
const SHOT_STEP_MS = 200;
const KEY_MS = 60000;
const CONTRAST_MS = 60000;
const KEY_TABS = 50;
const LH_GROUPS = ['performance', 'accessibility', 'best-practices', 'seo'];
const LH_CLI = path.join(ROOT, 'node_modules', 'lighthouse', 'cli', 'index.js');
const LH_LOG = path.join(CHECKS_DIR, 'lighthouse.log');
const CHROME_EXE = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const CHROME_MISSING = /No Chrome installations found/;
const PHONE_RE = /(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4}/;
const BANNED_FILE = path.join(os.homedir(), '.claude', 'profile-site-banned-terms.txt');
const PRIVACY_SKIP_EXT = new Set([
  '.png', '.jpg', '.jpeg', '.webp', '.gif', '.ico', '.pdf', '.glb', '.woff', '.woff2', '.ttf',
]);
const PHOTO_EXT = new Set(['.jpg', '.jpeg', '.png', '.webp', '.tif', '.tiff', '.heic', '.avif']);
const CAMERA_ID_TAGS = ['Make', 'Model', 'BodySerialNumber', 'SerialNumber', 'LensSerialNumber', 'CameraOwnerName', 'Artist'];

const stderr = (msg) => process.stderr.write(`${msg}\n`);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// Compares a value with optional min and max. A missing bound is not checked.
function inRange(value, limit) {
  if (limit.min != null && value < limit.min) return false;
  if (limit.max != null && value > limit.max) return false;
  return true;
}

// Writes "min..max". A missing bound stays empty, so {max: 0} gives "..0".
function limitText(limit) {
  return `${limit.min ?? ''}..${limit.max ?? ''}`;
}

function checkLine(name, value, limit, pass) {
  return `CHECK ${name} ${value} ${limitText(limit)} ${pass ? 'PASS' : 'FAIL'}`;
}

// Returns the middle value. 3 values give index 1.
function median(values) {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.floor(sorted.length / 2)];
}

// True for 3D scene requests: the path contains "scene" or ends in .glb.
function isSceneUrl(url) {
  const { pathname } = new URL(url);
  return /scene/i.test(pathname) || pathname.endsWith('.glb');
}

// Returns the screenshot file for a viewport width, for example .checks/shot-360.png.
function shotPath(width) {
  return path.join(CHECKS_DIR, `shot-${width}.png`);
}

// Counts stops with no visible focus, plus stops where pos is lower than the stop before.
function focusFailures(stops) {
  let failures = 0;
  for (let i = 0; i < stops.length; i += 1) {
    if (!stops[i].visible) failures += 1;
    if (i > 0 && stops[i].pos < stops[i - 1].pos) failures += 1;
  }
  return failures;
}

// Parses "rgb(r, g, b)" or "rgba(r, g, b, a)" into { r, g, b, a }. a defaults to 1. Returns null when no match.
function parseRgb(str) {
  const match = /^rgba?\(\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*(?:,\s*(\d+(?:\.\d+)?)\s*)?\)$/.exec(str);
  if (!match) return null;
  return {
    r: Number(match[1]),
    g: Number(match[2]),
    b: Number(match[3]),
    a: match[4] === undefined ? 1 : Number(match[4]),
  };
}

// Converts one sRGB channel (0-255) to linear light, as WCAG 2 defines it.
function linearChannel(value) {
  const c = value / 255;
  return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

// WCAG 2 contrast ratio of two { r, g, b } colours. Ranges from 1 to 21.
function contrastRatio(fg, bg) {
  const luminance = (c) =>
    0.2126 * linearChannel(c.r) + 0.7152 * linearChannel(c.g) + 0.0722 * linearChannel(c.b);
  const a = luminance(fg);
  const b = luminance(bg);
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

// Rounds to 2 decimals.
function round2(value) {
  return Math.round(value * 100) / 100;
}

// Finds phone numbers and banned terms, one finding per line per kind. terms must be lowercase.
// Returns [{ line, kind, term }]. line is 1-based. term is the 1-based index of the first matching term, or 0 for phone.
function scanText(text, terms) {
  const findings = [];
  const lines = text.split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    const line = i + 1;
    if (PHONE_RE.test(lines[i])) findings.push({ line, kind: 'phone', term: 0 });
    const lower = lines[i].toLowerCase();
    const hit = terms.findIndex((term) => lower.includes(term));
    if (hit !== -1) findings.push({ line, kind: 'banned', term: hit + 1 });
  }
  return findings;
}

// Returns the kinds of private photo metadata: 'gps' and 'camera-id', at most one each. Returns [] when exifreader
// reports no metadata. Throws every other error, such as UnsupportedFormatError for bytes no image format matches.
function photoFindings(bytes) {
  let tags;
  try {
    tags = ExifReader.load(bytes, { expanded: true });
  } catch (err) {
    if (err instanceof ExifReader.errors.MetadataMissingError) return [];
    throw err;
  }
  const findings = [];
  const gpsGroup = tags.gps ?? {};
  if (gpsGroup.Latitude !== undefined || gpsGroup.Longitude !== undefined) findings.push('gps');
  const exifGroup = tags.exif ?? {};
  if (CAMERA_ID_TAGS.some((name) => exifGroup[name] !== undefined)) findings.push('camera-id');
  return findings;
}

// Returns the text of a PDF buffer. Throws when the PDF cannot be parsed.
async function pdfText(buffer) {
  const parser = new PDFParse({ data: new Uint8Array(buffer) });
  try {
    const result = await parser.getText();
    return result.text;
  } finally {
    await parser.destroy();
  }
}

// Returns the info dictionary of a PDF buffer, as pdf-parse reads it. Throws when the PDF cannot be parsed.
async function pdfInfo(buffer) {
  const parser = new PDFParse({ data: new Uint8Array(buffer) });
  try {
    const result = await parser.getInfo();
    return result.info;
  } finally {
    await parser.destroy();
  }
}

// Finds author, phone and banned-term metadata in a PDF info dictionary. terms must be lowercase.
// Returns [{ kind, term }]. term is the 1-based index of the banned term, or 0 for other kinds.
function pdfMetaFindings(info, terms) {
  const values = info ?? {};
  const findings = [];
  if (typeof values.Author === 'string' && values.Author.trim() !== '') findings.push({ kind: 'author', term: 0 });
  for (const [key, value] of Object.entries(values)) {
    // Date strings such as D:20261225013000Z hold 14 digits, which PHONE_RE matches, so dates are skipped.
    if (typeof value !== 'string' || key === 'CreationDate' || key === 'ModDate') continue;
    for (const finding of scanText(value, terms)) findings.push({ kind: finding.kind, term: finding.term });
  }
  return findings;
}

// Builds a one-page PDF with text in Helvetica. With info, adds an Info dictionary of string values.
// text and info values must not contain ( ) or backslashes.
function minimalPdf(text, info) {
  const stream = `BT /F1 12 Tf 20 100 Td (${text}) Tj ET`;
  const objects = [
    '<< /Type /Catalog /Pages 2 0 R >>',
    '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    `<< /Length ${Buffer.byteLength(stream)} >>\nstream\n${stream}\nendstream`,
  ];
  let infoRef = '';
  if (info) {
    const entries = Object.entries(info).map(([key, value]) => `/${key} (${value})`);
    objects.push(`<< ${entries.join(' ')} >>`);
    infoRef = ` /Info ${objects.length} 0 R`;
  }
  let body = '%PDF-1.4\n';
  const offsets = [];
  objects.forEach((object, i) => {
    offsets.push(Buffer.byteLength(body));
    body += `${i + 1} 0 obj\n${object}\nendobj\n`;
  });
  const xref = Buffer.byteLength(body);
  body += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  for (const offset of offsets) body += `${String(offset).padStart(10, '0')} 00000 n \n`;
  body += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R${infoRef} >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(body, 'latin1');
}

// Bytes of RATIONAL values, each [numerator, denominator], little-endian.
function rationalBytes(pairs) {
  const out = Buffer.alloc(pairs.length * 8);
  pairs.forEach(([num, den], i) => {
    out.writeUInt32LE(num, i * 8);
    out.writeUInt32LE(den, i * 8 + 4);
  });
  return out;
}

// Little-endian TIFF block. ifds[0] is IFD0, at offset 8. An entry is { tag, type, count, bytes }, or
// { tag, type, count, ifd } for a LONG pointer to ifds[ifd]. A value over 4 bytes goes after the IFDs.
function tiffBlock(ifds) {
  const ifdSize = (entries) => 2 + entries.length * 12 + 4;
  const offsets = [];
  let cursor = 8;
  for (const entries of ifds) {
    offsets.push(cursor);
    cursor += ifdSize(entries);
  }
  const data = [];
  const ifdBuffers = ifds.map((entries) => {
    const out = Buffer.alloc(ifdSize(entries));
    out.writeUInt16LE(entries.length, 0);
    entries.forEach((entry, i) => {
      const at = 2 + i * 12;
      let value = entry.bytes;
      if (entry.ifd !== undefined) {
        value = Buffer.alloc(4);
        value.writeUInt32LE(offsets[entry.ifd], 0);
      }
      out.writeUInt16LE(entry.tag, at);
      out.writeUInt16LE(entry.type, at + 2);
      out.writeUInt32LE(entry.count, at + 4);
      if (value.length <= 4) {
        value.copy(out, at + 8);
      } else {
        out.writeUInt32LE(cursor, at + 8);
        const padded = value.length % 2 === 0 ? value : Buffer.concat([value, Buffer.alloc(1)]);
        data.push(padded);
        cursor += padded.length;
      }
    });
    return out;
  });
  const header = Buffer.from([0x49, 0x49, 0x2a, 0x00, 0x08, 0x00, 0x00, 0x00]);
  return Buffer.concat([header, ...ifdBuffers, ...data]);
}

// JPEG with one APP1 Exif segment that holds tiffBlock(ifds), and no image data.
function exifJpeg(ifds) {
  const payload = Buffer.concat([Buffer.from('Exif\0\0', 'latin1'), tiffBlock(ifds)]);
  const length = Buffer.alloc(2);
  length.writeUInt16BE(payload.length + 2, 0);
  return Buffer.concat([Buffer.from([0xff, 0xd8, 0xff, 0xe1]), length, payload, Buffer.from([0xff, 0xd9])]);
}

// Returns 0 when the assertions pass, 1 when one fails.
async function selftest() {
  try {
    assert.equal(inRange(0, { max: 0 }), true);
    assert.equal(inRange(1, { max: 0 }), false);
    assert.equal(inRange(200, { min: 200, max: 200 }), true);
    assert.equal(inRange(199, { min: 200, max: 200 }), false);
    assert.equal(inRange(201, { min: 200, max: 200 }), false);
    assert.equal(inRange(-1, { min: 200, max: 200 }), false);
    assert.equal(checkLine('build', 0, { max: 0 }, true), 'CHECK build 0 ..0 PASS');
    assert.equal(
      checkLine('preview', 200, { min: 200, max: 200 }, true),
      'CHECK preview 200 200..200 PASS',
    );
    assert.equal(
      checkLine('preview', -1, { min: 200, max: 200 }, false),
      'CHECK preview -1 200..200 FAIL',
    );
    assert.equal(median([90, 100, 95]), 95);
    assert.equal(median([100, 100, 70]), 100);
    assert.equal(isSceneUrl('http://localhost:4173/assets/SceneA-1.js'), true);
    assert.equal(isSceneUrl('http://localhost:4173/models/oyster.glb'), true);
    assert.equal(isSceneUrl('http://localhost:4173/assets/index-1.js'), false);
    assert.equal(isSceneUrl('http://localhost:4173/'), false);
    assert.equal(path.basename(shotPath(360)), 'shot-360.png');
    assert.equal(path.basename(shotPath(1280)), 'shot-1280.png');
    assert.equal(path.dirname(shotPath(360)), CHECKS_DIR);
    assert.equal(focusFailures([]), 0);
    assert.equal(focusFailures([{ pos: 1, visible: true }, { pos: 2, visible: true }]), 0);
    assert.equal(focusFailures([{ pos: 2, visible: true }, { pos: 1, visible: true }]), 1);
    assert.equal(focusFailures([{ pos: 1, visible: false }]), 1);
    const black = { r: 0, g: 0, b: 0 };
    const white = { r: 255, g: 255, b: 255 };
    assert.equal(round2(contrastRatio(black, white)), 21);
    assert.equal(round2(contrastRatio(white, white)), 1);
    assert.equal(round2(contrastRatio({ r: 118, g: 118, b: 118 }, white)), 4.54);
    assert.equal(round2(contrastRatio({ r: 119, g: 119, b: 119 }, white)), 4.48);
    assert.deepEqual(parseRgb('rgb(1, 2, 3)'), { r: 1, g: 2, b: 3, a: 1 });
    assert.equal(parseRgb('rgba(1, 2, 3, 0.5)').a, 0.5);
    assert.equal(parseRgb('red'), null);
    for (const text of ['555-123-4567', '(555) 123-4567', '+1 555 123 4567', '5551234567']) {
      assert.deepEqual(scanText(text, []), [{ line: 1, kind: 'phone', term: 0 }]);
    }
    for (const text of ['2026-12-25', '1280x800']) {
      assert.deepEqual(scanText(text, []), []);
    }
    assert.deepEqual(scanText('Hello Salesforce', ['salesforce']), [
      { line: 1, kind: 'banned', term: 1 },
    ]);
    assert.deepEqual(scanText('clean line', ['salesforce']), []);
    assert.equal(scanText('Salesforce and salesforce', ['salesforce']).length, 1);
    assert.deepEqual(scanText('hello\n555-123-4567', []), [{ line: 2, kind: 'phone', term: 0 }]);
    assert.equal(path.basename(BANNED_FILE), 'profile-site-banned-terms.txt');
    const extracted = await pdfText(minimalPdf('HELLO-PDF 555-123-4567'));
    assert.ok(extracted.includes('HELLO-PDF'));
    assert.ok(scanText(extracted, []).some((finding) => finding.kind === 'phone'));
    const pkg = JSON.parse(fs.readFileSync(path.join(ROOT, 'package.json'), 'utf8'));
    assert.match(pkg.devDependencies['pdf-parse'], /^\d/);
    assert.match(pkg.devDependencies.exifreader, /^\d/);
    // Photo fixtures are built in memory. Coordinates are placeholder values.
    const gpsPhoto = exifJpeg([
      [{ tag: 0x8825, type: 4, count: 1, ifd: 1 }],
      [
        { tag: 0x0001, type: 2, count: 2, bytes: Buffer.from('N\0', 'latin1') },
        { tag: 0x0002, type: 5, count: 3, bytes: rationalBytes([[1, 1], [2, 1], [3, 1]]) },
        { tag: 0x0003, type: 2, count: 2, bytes: Buffer.from('W\0', 'latin1') },
        { tag: 0x0004, type: 5, count: 3, bytes: rationalBytes([[4, 1], [5, 1], [6, 1]]) },
      ],
    ]);
    assert.deepEqual(photoFindings(gpsPhoto), ['gps']);
    const cameraPhoto = exifJpeg([[{ tag: 0x010f, type: 2, count: 5, bytes: Buffer.from('Test\0', 'latin1') }]]);
    assert.deepEqual(photoFindings(cameraPhoto), ['camera-id']);
    assert.deepEqual(photoFindings(Buffer.from([0xff, 0xd8, 0xff, 0xd9])), []);
    // Junk bytes match no image format, so exifreader throws UnsupportedFormatError, which photoFindings rethrows.
    // The selftest accepts that error or []. The junk is a fixed pattern, so the run is repeatable.
    const junk = Buffer.from(Array.from({ length: 64 }, (_, i) => (i * 37 + 11) % 256));
    let junkOutcome;
    try {
      junkOutcome = photoFindings(junk);
    } catch (err) {
      junkOutcome = err.name;
    }
    assert.ok(junkOutcome === 'UnsupportedFormatError' || (Array.isArray(junkOutcome) && junkOutcome.length === 0));
    const authorInfo = await pdfInfo(minimalPdf('AUTHOR', { Author: 'Test Person' }));
    assert.deepEqual(pdfMetaFindings(authorInfo, []), [{ kind: 'author', term: 0 }]);
    assert.deepEqual(pdfMetaFindings(await pdfInfo(minimalPdf('NO INFO')), []), []);
    const phoneInfo = await pdfInfo(minimalPdf('PHONE', { Title: 'call 555-123-4567' }));
    assert.deepEqual(pdfMetaFindings(phoneInfo, []), [{ kind: 'phone', term: 0 }]);
    const bannedInfo = await pdfInfo(minimalPdf('BANNED', { Title: 'Salesforce' }));
    assert.deepEqual(pdfMetaFindings(bannedInfo, ['salesforce']), [{ kind: 'banned', term: 1 }]);
    const dateInfo = await pdfInfo(minimalPdf('DATES', { CreationDate: 'D:20261225013000Z', ModDate: 'D:20261225013000Z' }));
    assert.deepEqual(pdfMetaFindings(dateInfo, []), []);
    return 0;
  } catch (err) {
    stderr(`selftest: ${err.message}`);
    return 1;
  }
}

// Runs `npm run <name>` and returns its exit code. No exit code counts as 1.
function runNpm(name) {
  fs.mkdirSync(CHECKS_DIR, { recursive: true });
  const fd = fs.openSync(path.join(CHECKS_DIR, `${name}.log`), 'w');
  try {
    const res = spawnSync('npm', ['run', name], {
      cwd: ROOT,
      shell: true,
      stdio: ['ignore', fd, fd],
    });
    if (res.error || res.status === null) {
      stderr(`${name}: no exit code (${res.error?.message ?? res.signal}), see .checks/${name}.log`);
      return 1;
    }
    if (res.status !== 0) stderr(`${name}: exit ${res.status}, see .checks/${name}.log`);
    return res.status;
  } finally {
    fs.closeSync(fd);
  }
}

// True when something already listens on the preview port.
function portBusy() {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.once('error', () => resolve(true));
    server.once('listening', () => server.close(() => resolve(false)));
    server.listen(PORT);
  });
}

// Stops the server and its children. Windows: taskkill /T /F /PID.
function killTree(child) {
  if (process.platform === 'win32') {
    spawnSync('taskkill', ['/T', '/F', '/PID', String(child.pid)], { stdio: 'ignore' });
    return;
  }
  try {
    process.kill(-child.pid, 'SIGTERM');
  } catch {
    // The group is already gone.
  }
}

// Resolves when the child exits, or after ms.
function waitExit(child, ms) {
  if (child.exitCode !== null || child.signalCode !== null) return Promise.resolve();
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    child.once('exit', () => {
      clearTimeout(timer);
      resolve();
    });
  });
}

// Starts the preview server, polls it, runs `during` while it is up, then stops it.
// Returns the HTTP status or -1.
async function runPreview(during) {
  fs.mkdirSync(CHECKS_DIR, { recursive: true });
  const fd = fs.openSync(path.join(CHECKS_DIR, 'preview.log'), 'w');
  let child = null;
  try {
    if (await portBusy()) {
      stderr(`preview: port ${PORT} is busy, check failed`);
      return -1;
    }
    child = spawn('npm', ['run', 'preview', '--', '--port', String(PORT), '--strictPort'], {
      cwd: ROOT,
      shell: true,
      stdio: ['ignore', fd, fd],
      detached: process.platform !== 'win32',
    });
    child.once('error', (err) => stderr(`preview: ${err.message}`));

    let status = -1;
    const deadline = Date.now() + POLL_FOR_MS;
    while (Date.now() < deadline) {
      let res = null;
      try {
        res = await fetch(PREVIEW_URL, { signal: AbortSignal.timeout(2000) });
      } catch {
        // Not up yet.
      }
      if (res) {
        status = res.status;
        await res.arrayBuffer().catch(() => {});
        break;
      }
      await sleep(POLL_EVERY_MS);
    }
    if (status === -1) {
      stderr(`preview: no answer from ${PREVIEW_URL} in ${POLL_FOR_MS / 1000} s, see .checks/preview.log`);
    }
    if (status !== -1 && during) await during();
    return status;
  } finally {
    if (child) {
      killTree(child);
      await waitExit(child, 5000);
      if (await portBusy()) stderr(`preview: port ${PORT} still busy after stop`);
    }
    fs.closeSync(fd);
  }
}

// Lists all files under dir, recursively.
function listFiles(dir) {
  return fs.readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(dir, entry.name);
    return entry.isDirectory() ? listFiles(full) : [full];
  });
}

// sha256 over the src/ files in sorted path order. Each file adds its path and bytes.
function srcHash() {
  const files = listFiles(path.join(ROOT, 'src'))
    .map((file) => path.relative(ROOT, file).split(path.sep).join('/'))
    .sort();
  const hash = crypto.createHash('sha256');
  for (const file of files) {
    hash.update(`${file}\0`);
    hash.update(fs.readFileSync(path.join(ROOT, file)));
  }
  return hash.digest('hex');
}

// Runs one Lighthouse audit. Failed groups get -1. missingChrome is true when Chrome was not found.
function lighthouseRun(n, env) {
  const failed = { scores: Object.fromEntries(LH_GROUPS.map((id) => [id, -1])), missingChrome: false };
  const out = path.join(CHECKS_DIR, `lh-${n}.json`);
  fs.rmSync(out, { force: true });
  const res = spawnSync(
    process.execPath,
    [
      LH_CLI,
      PREVIEW_URL,
      '--output=json',
      `--output-path=${out}`,
      '--chrome-flags=--headless=new',
      '--quiet',
      `--only-categories=${LH_GROUPS.join(',')}`,
    ],
    { cwd: ROOT, env, stdio: ['ignore', 'ignore', 'pipe'], encoding: 'utf8' },
  );
  const log = res.stderr ?? '';
  fs.appendFileSync(LH_LOG, `--- run ${n} ---\n${log}`);
  if (res.status !== 0) {
    const code = res.status ?? res.signal ?? res.error?.message;
    const detail = log.split('\n').find((line) => /error/i.test(line))?.trim() ?? 'no error text';
    stderr(`lighthouse run ${n}: exit ${code}, ${detail}`);
    return { ...failed, missingChrome: CHROME_MISSING.test(log) };
  }
  let json;
  try {
    json = JSON.parse(fs.readFileSync(out, 'utf8'));
  } catch (err) {
    stderr(`lighthouse run ${n}: no readable report, ${err.message}`);
    return failed;
  }
  const scores = {};
  for (const id of LH_GROUPS) {
    const score = json?.categories?.[id]?.score;
    if (typeof score === 'number') {
      scores[id] = Math.round(score * 100);
    } else {
      stderr(`lighthouse run ${n}: no ${id} score`);
      scores[id] = -1;
    }
  }
  return { scores, missingChrome: false };
}

// Runs Lighthouse 3 times. Retries with CHROME_PATH when every run says Chrome was not found.
// Returns group id -> 3 scores.
function runLighthouse() {
  fs.mkdirSync(CHECKS_DIR, { recursive: true });
  fs.writeFileSync(LH_LOG, '');
  const attempt = (env) => [1, 2, 3].map((n) => lighthouseRun(n, env));
  let runs = attempt(process.env);
  if (runs.every((run) => run.missingChrome)) {
    stderr(`lighthouse: Chrome not found, retry with CHROME_PATH=${CHROME_EXE}`);
    runs = attempt({ ...process.env, CHROME_PATH: CHROME_EXE });
  }
  return Object.fromEntries(LH_GROUPS.map((id) => [id, runs.map((run) => run.scores[id])]));
}

// Counts visible h1 with text, with 3D scene requests blocked. Returns -1 on failure.
async function runTextFirst() {
  let browser = null;
  let timer = null;
  const timedOut = new Promise((_, reject) => {
    timer = setTimeout(() => {
      reject(new Error(`timed out after ${TEXT_FIRST_MS / 1000} s`));
    }, TEXT_FIRST_MS);
  });
  const count = async () => {
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage();
    await page.route('**/*', async (route) => {
      if (isSceneUrl(route.request().url())) await route.abort();
      else await route.continue();
    });
    await page.goto(PREVIEW_URL, { timeout: 15000, waitUntil: 'load' });
    const heads = page.locator('h1');
    const total = await heads.count();
    let visible = 0;
    for (let i = 0; i < total; i += 1) {
      const head = heads.nth(i);
      if (!(await head.isVisible())) continue;
      if ((await head.textContent())?.trim()) visible += 1;
    }
    return visible;
  };
  try {
    return await Promise.race([count(), timedOut]);
  } catch (err) {
    stderr(`text-first: ${err.message}`);
    return -1;
  } finally {
    clearTimeout(timer);
    if (browser) await browser.close().catch(() => {});
  }
}

// Scrolls down one viewport height at a time to the bottom, then back to the top.
async function scrollThrough(page) {
  let atBottom = false;
  while (!atBottom) {
    atBottom = await page.evaluate(() => {
      window.scrollBy({ top: window.innerHeight, behavior: 'instant' });
      return window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 1;
    });
    await sleep(SHOT_STEP_MS);
  }
  await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
}

// Takes one full-page PNG per width in SHOT_WIDTHS. Returns how many of those PNG files exist after the run.
// Returns -1 when the run throws or times out.
async function runScreenshots() {
  let browser = null;
  let timer = null;
  const timedOut = new Promise((_, reject) => {
    timer = setTimeout(() => {
      reject(new Error(`timed out after ${SHOT_MS / 1000} s`));
    }, SHOT_MS);
  });
  const shoot = async (width) => {
    const file = shotPath(width);
    let page = null;
    try {
      page = await browser.newPage({ viewport: { width, height: SHOT_HEIGHT } });
      await page.goto(PREVIEW_URL, { timeout: 15000, waitUntil: 'load' });
      await scrollThrough(page);
      await page.screenshot({ path: file, fullPage: true });
    } catch (err) {
      fs.rmSync(file, { force: true });
      stderr(`screenshots ${width}: ${err.message}`);
    } finally {
      if (page) await page.close().catch(() => {});
    }
  };
  const run = async () => {
    for (const width of SHOT_WIDTHS) fs.rmSync(shotPath(width), { force: true });
    browser = await chromium.launch({ headless: true });
    for (const width of SHOT_WIDTHS) await shoot(width);
    return SHOT_WIDTHS.filter((width) => fs.existsSync(shotPath(width))).length;
  };
  try {
    return await Promise.race([run(), timedOut]);
  } catch (err) {
    stderr(`screenshots: ${err.message}`);
    return -1;
  } finally {
    clearTimeout(timer);
    if (browser) await browser.close().catch(() => {});
  }
}

// Presses Tab up to KEY_TABS times and records each focused element. Returns focusFailures for the stops.
// Returns -1 when the run throws or times out.
async function runKeyboard() {
  let browser = null;
  let timer = null;
  const timedOut = new Promise((_, reject) => {
    timer = setTimeout(() => {
      reject(new Error(`timed out after ${KEY_MS / 1000} s`));
    }, KEY_MS);
  });
  const tab = async () => {
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    await page.goto(PREVIEW_URL, { timeout: 15000, waitUntil: 'load' });
    const stops = [];
    for (let i = 0; i < KEY_TABS; i += 1) {
      await page.keyboard.press('Tab');
      const stop = await page.evaluate(() => {
        const el = document.activeElement;
        if (!el || el === document.body) return null;
        const style = getComputedStyle(el);
        const outline = style.outlineStyle !== 'none' && parseFloat(style.outlineWidth) > 0;
        return {
          pos: Array.prototype.indexOf.call(document.querySelectorAll('*'), el),
          visible: outline || style.boxShadow !== 'none',
        };
      });
      if (!stop) break;
      stops.push(stop);
    }
    if (stops.length === 0) stderr('keyboard: 0 focusable elements');
    return focusFailures(stops);
  };
  try {
    return await Promise.race([tab(), timedOut]);
  } catch (err) {
    stderr(`keyboard: ${err.message}`);
    return -1;
  } finally {
    clearTimeout(timer);
    if (browser) await browser.close().catch(() => {});
  }
}

// Reads the text colour of each visible element with direct text, and the first opaque background above it.
// Returns the lowest contrast ratio. Returns -1 when the run throws or times out, finds no text, or cannot parse a colour.
async function runContrast() {
  let browser = null;
  let timer = null;
  const timedOut = new Promise((_, reject) => {
    timer = setTimeout(() => {
      reject(new Error(`timed out after ${CONTRAST_MS / 1000} s`));
    }, CONTRAST_MS);
  });
  // Background images, gradients and canvas are not read.
  // Backgrounds with alpha below 1 are skipped, so translucent backgrounds are skipped.
  const readColours = async () => {
    browser = await chromium.launch({ headless: true });
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
    await page.goto(PREVIEW_URL, { timeout: 15000, waitUntil: 'load' });
    return page.evaluate(() => {
      // A colour that is not rgb() or rgba() counts as opaque, so Node rejects it.
      const opaque = (css) => {
        if (!css.startsWith('rgb')) return true;
        const nums = css.match(/[\d.]+/g) ?? [];
        return nums.length === 3 || Number(nums[3]) === 1;
      };
      const samples = [];
      for (const el of document.querySelectorAll('*')) {
        const hasText = Array.from(el.childNodes).some(
          (node) => node.nodeType === Node.TEXT_NODE && node.textContent.trim() !== '',
        );
        if (!hasText) continue;
        const style = getComputedStyle(el);
        if (el.getClientRects().length === 0 || style.visibility !== 'visible') continue;
        let bg = null;
        for (let node = el; node && !bg; node = node.parentElement) {
          const css = getComputedStyle(node).backgroundColor;
          if (opaque(css)) bg = css;
        }
        samples.push({ fg: style.color, bg: bg ?? 'rgb(255, 255, 255)' });
      }
      return samples;
    });
  };
  let samples;
  try {
    samples = await Promise.race([readColours(), timedOut]);
  } catch (err) {
    stderr(`contrast: ${err.message}`);
    return -1;
  } finally {
    clearTimeout(timer);
    if (browser) await browser.close().catch(() => {});
  }
  if (samples.length === 0) {
    stderr('contrast: 0 visible elements with text');
    return -1;
  }
  let lowest = Infinity;
  for (const pair of samples) {
    const fg = parseRgb(pair.fg);
    const bg = parseRgb(pair.bg);
    if (!fg || !bg) {
      stderr(`contrast: cannot parse ${pair.fg} on ${pair.bg}`);
      return -1;
    }
    // Translucent text is blended over the background first.
    const a = fg.a;
    const text =
      a < 1
        ? { r: fg.r * a + bg.r * (1 - a), g: fg.g * a + bg.g * (1 - a), b: fg.b * a + bg.b * (1 - a) }
        : fg;
    lowest = Math.min(lowest, contrastRatio(text, bg));
  }
  return round2(lowest);
}

// Reads BANNED_FILE. Skips blank lines and lines that start with #. Returns lowercase terms.
// Throws a plain Error when the file cannot be read or has no terms.
function loadTerms() {
  let text;
  try {
    text = fs.readFileSync(BANNED_FILE, 'utf8');
  } catch {
    throw new Error(`banned terms file cannot be read: ${BANNED_FILE}`);
  }
  const terms = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line !== '' && !line.startsWith('#'))
    .map((line) => line.toLowerCase());
  if (terms.length === 0) throw new Error('banned terms file has no terms');
  return terms;
}

// Scans src/, public/ and index.html as text, and the extracted text of PDFs in public/.
// Prints one line per finding, never the term or line text. The PDF error is the class name only.
// Returns the finding count, or -1 when the terms or a file cannot be read or parsed.
async function runPrivacy() {
  let terms;
  try {
    terms = loadTerms();
  } catch (err) {
    stderr(`privacy: ${err.message}`);
    return -1;
  }
  let files;
  let pdfs;
  try {
    const publicFiles = listFiles(path.join(ROOT, 'public'));
    files = [...listFiles(path.join(ROOT, 'src')), ...publicFiles, path.join(ROOT, 'index.html')];
    pdfs = publicFiles.filter((file) => path.extname(file).toLowerCase() === '.pdf');
  } catch (err) {
    stderr(`privacy: cannot list files (${err.code ?? 'error'})`);
    return -1;
  }
  let count = 0;
  const report = (rel, text) => {
    for (const finding of scanText(text, terms)) {
      const what = finding.kind === 'phone' ? 'phone' : `banned #${finding.term}`;
      stderr(`privacy: ${rel}:${finding.line} ${what}`);
      count += 1;
    }
  };
  for (const file of files) {
    if (PRIVACY_SKIP_EXT.has(path.extname(file).toLowerCase())) continue;
    const rel = path.relative(ROOT, file).split(path.sep).join('/');
    let text;
    try {
      text = fs.readFileSync(file, 'utf8');
    } catch (err) {
      stderr(`privacy: cannot read ${rel} (${err.code ?? 'error'})`);
      return -1;
    }
    report(rel, text);
  }
  for (const file of pdfs) {
    const rel = path.relative(ROOT, file).split(path.sep).join('/');
    let bytes;
    try {
      bytes = fs.readFileSync(file);
    } catch (err) {
      stderr(`privacy: cannot read ${rel} (${err.code ?? 'error'})`);
      return -1;
    }
    let text;
    try {
      text = await pdfText(bytes);
    } catch (err) {
      stderr(`privacy: cannot parse ${rel} (${err.name ?? 'error'})`);
      return -1;
    }
    report(rel, text);
  }
  return count;
}

// Scans photos and PDFs in public/ for GPS, camera IDs, PDF authors, phone numbers and banned terms.
// Prints one line per finding, never a tag value, coordinate, info value or term. Errors name the file and error class only.
// Returns the finding count, or -1 when the terms, the file list, a read, a PDF parse or a photo read fails.
async function runMetadata() {
  let terms;
  try {
    terms = loadTerms();
  } catch (err) {
    stderr(`metadata: ${err.message}`);
    return -1;
  }
  let files;
  try {
    files = listFiles(path.join(ROOT, 'public'));
  } catch (err) {
    stderr(`metadata: cannot list files (${err.code ?? 'error'})`);
    return -1;
  }
  let count = 0;
  for (const file of files) {
    const ext = path.extname(file).toLowerCase();
    const isPhoto = PHOTO_EXT.has(ext);
    if (!isPhoto && ext !== '.pdf') continue;
    const rel = path.relative(ROOT, file).split(path.sep).join('/');
    let bytes;
    try {
      bytes = fs.readFileSync(file);
    } catch (err) {
      stderr(`metadata: cannot read ${rel} (${err.code ?? 'error'})`);
      return -1;
    }
    let kinds;
    try {
      kinds = isPhoto
        ? photoFindings(bytes)
        : pdfMetaFindings(await pdfInfo(bytes), terms).map((f) => (f.kind === 'banned' ? `banned #${f.term}` : f.kind));
    } catch (err) {
      stderr(`metadata: cannot ${isPhoto ? 'read' : 'parse'} ${rel} (${err.name ?? 'error'})`);
      return -1;
    }
    for (const kind of kinds) {
      stderr(`metadata: ${rel} ${kind}`);
      count += 1;
    }
  }
  return count;
}

async function main() {
  fs.mkdirSync(CHECKS_DIR, { recursive: true });
  const limits = JSON.parse(fs.readFileSync(path.join(ROOT, 'check-limits.json'), 'utf8')).checks;
  const hash = srcHash();
  const results = [];

  const record = (name, value, runs) => {
    const limit = limits[name] ?? {};
    const pass = inRange(value, limit);
    const entry = { name, value, min: limit.min ?? null, max: limit.max ?? null, pass };
    if (runs) entry.runs = runs;
    results.push(entry);
    console.log(checkLine(name, value, limit, pass));
  };

  record('selftest', await selftest());
  record('build', runNpm('build'));
  record('lint', runNpm('lint'));
  let lh = null;
  let textFirst = -1;
  let shots = -1;
  let keyboard = -1;
  let contrast = -1;
  let stillPasses = -1;
  let scenePasses = -1;
  record(
    'preview',
    await runPreview(async () => {
      lh = runLighthouse();
      textFirst = await runTextFirst();
      shots = await runScreenshots();
      keyboard = await runKeyboard();
      contrast = await runContrast();
      [stillPasses, scenePasses] = await Promise.all([runStillChecksAsync(PREVIEW_URL, CHECKS_DIR), runSceneAChecksAsync(PREVIEW_URL, CHECKS_DIR)]);
    }),
  );
  for (const id of LH_GROUPS) {
    if (lh) record(`lighthouse-${id}`, median(lh[id]), lh[id]);
    else record(`lighthouse-${id}`, -1, []);
  }
  record('text-first', textFirst);
  record('screenshots', shots);
  record('keyboard', keyboard);
  record('contrast', contrast);
  record('still', stillPasses);
  record('scene-a', scenePasses);
  record('privacy', await runPrivacy());
  record('metadata', await runMetadata());

  fs.writeFileSync(
    path.join(CHECKS_DIR, 'report.json'),
    `${JSON.stringify({ timestamp: new Date().toISOString(), srcHash: hash, checks: results }, null, 2)}\n`,
  );
  process.exitCode = results.every((r) => r.pass) ? 0 : 1;
}

main().catch((err) => {
  stderr(`check: ${err.stack ?? err}`);
  process.exitCode = 1;
});
