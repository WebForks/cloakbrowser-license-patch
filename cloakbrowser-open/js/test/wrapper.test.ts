import assert from "node:assert/strict";
import fs from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { describe, it } from "node:test";

import {
  DEFAULT_BLINK_SETTINGS,
  ENV_BINARY_PATH,
  HARDENED_CHROME_ARGS,
  IGNORE_DEFAULT_ARGS,
  IsolatedWorld,
  MmdbReader,
  SEED_FILE,
  SEED_MAX,
  SEED_MIN,
  buildChromeArgs,
  buildContextOptions,
  buildLaunchOptions,
  buildPuppeteerOptions,
  createRng,
  extractProxyIp,
  generatePersona,
  generateSeed,
  hasWindowsFontFiles,
  humanizeBrowser,
  humanizePage,
  humanizePuppeteerBrowser,
  humanizePuppeteerPage,
  isValidSeedText,
  keyInfo,
  launch,
  launchContext,
  launchPersistentContext,
  launchPuppeteer,
  normalizeProxyUrl,
  personaSummary,
  planClickTiming,
  planMouseMove,
  planMouseStroke,
  planScroll,
  readSeed,
  renderMacosFontconfig,
  renderWindowsFontconfig,
  resolveBinaryPath,
  resolveExitIp,
  resolveGeoipFromDb,
  resolveHumanConfig,
  resolveProxy,
  resolvePuppeteerProxyArgs,
  resolveSeed,
  seedWidevineHint,
  setupFontconfigEnv,
  typingSchedule,
  writeSeed,
} from "../src/index.ts";
import type { ElementTargetInfo, SelectorStep } from "../src/human/world.ts";
import type { CdpSessionLike, HumanConfig } from "../src/types.ts";

function makeTempDir(prefix = "cloakbrowser-open-js-"): string {
  return fs.mkdtempSync(path.join(os.tmpdir(), prefix));
}

function makeFakeBinary(dir: string, name = "chrome"): string {
  const binPath = path.join(dir, name);
  fs.writeFileSync(binPath, "#!/bin/sh\nexit 0\n", { mode: 0o755 });
  return binPath;
}

const unsupportedLaunchPersistentContext = async (): Promise<never> => {
  throw new Error("launchPersistentContext should not be called in this test");
};

// ---------------------------------------------------------------------------
// Minimal MMDB v2 synthetic encoder for testing the pure-JS MmdbReader
// ---------------------------------------------------------------------------

function mmdbEncodeString(value: string): Buffer {
  const bytes = Buffer.from(value, "utf-8");
  assert.ok(bytes.length < 29, "test helper supports strings < 29 bytes");
  return Buffer.concat([Buffer.from([(2 << 5) | bytes.length]), bytes]);
}

function mmdbEncodeUint16(value: number): Buffer {
  if (value === 0) {
    return Buffer.from([(5 << 5) | 0]);
  }
  if (value <= 0xff) {
    return Buffer.from([(5 << 5) | 1, value]);
  }
  return Buffer.from([(5 << 5) | 2, (value >>> 8) & 0xff, value & 0xff]);
}

function mmdbEncodeUint32(value: number): Buffer {
  if (value === 0) {
    return Buffer.from([(6 << 5) | 0]);
  }
  const bytes: number[] = [];
  let v = value >>> 0;
  while (v > 0) {
    bytes.unshift(v & 0xff);
    v >>>= 8;
  }
  return Buffer.concat([Buffer.from([(6 << 5) | bytes.length]), Buffer.from(bytes)]);
}

function mmdbEncodeMap(entries: Array<[string, Buffer]>): Buffer {
  assert.ok(entries.length < 29);
  const parts: Buffer[] = [Buffer.from([(7 << 5) | entries.length])];
  for (const [k, v] of entries) {
    parts.push(mmdbEncodeString(k), v);
  }
  return Buffer.concat(parts);
}

/**
 * Build a minimal valid IPv4 MMDB v2 database (24-bit records) mapping:
 *   bit0=0 (0.0.0.0/1, e.g. 8.8.8.8)       -> DE / Europe/Berlin
 *   bit0=1 (128.0.0.0/1, e.g. 203.0.113.5) -> not found (nodeCount)
 */
function buildSyntheticMmdbV2(): Buffer {
  const nodeCount = 1;
  const recordSize = 24;
  const separator = Buffer.alloc(16, 0);

  // Data record at offset 0 of data section:
  // { country: { iso_code: "DE" }, location: { time_zone: "Europe/Berlin" } }
  const dataRecord = mmdbEncodeMap([
    ["country", mmdbEncodeMap([["iso_code", mmdbEncodeString("DE")]])],
    ["location", mmdbEncodeMap([["time_zone", mmdbEncodeString("Europe/Berlin")]])],
  ]);

  // Pointer to data offset 0 in MMDB tree: record = nodeCount + 16 + 0 = 17
  const leftRecord = nodeCount + 16;
  const rightRecord = nodeCount; // not found
  const tree = Buffer.from([
    (leftRecord >>> 16) & 0xff,
    (leftRecord >>> 8) & 0xff,
    leftRecord & 0xff,
    (rightRecord >>> 16) & 0xff,
    (rightRecord >>> 8) & 0xff,
    rightRecord & 0xff,
  ]);

  const marker = Buffer.from([
    0xab, 0xcd, 0xef,
    ...Buffer.from("MaxMind.com", "ascii"),
  ]);
  const metadata = mmdbEncodeMap([
    ["node_count", mmdbEncodeUint32(nodeCount)],
    ["record_size", mmdbEncodeUint16(recordSize)],
    ["ip_version", mmdbEncodeUint16(4)],
    ["database_type", mmdbEncodeString("GeoLite2-City")],
    ["binary_format_major_version", mmdbEncodeUint16(2)],
    ["binary_format_minor_version", mmdbEncodeUint16(0)],
  ]);

  return Buffer.concat([tree, separator, dataRecord, marker, metadata]);
}

function mmdbEncodePointer(offset: number): Buffer {
  assert.ok(offset >= 0 && offset < 2048, "test helper supports pointers < 2048");
  const ctrl = (1 << 5) | ((offset >>> 8) & 0x07);
  return Buffer.from([ctrl, offset & 0xff]);
}

/**
 * Build a minimal IPv4 MMDB v2 file with an arbitrary data record and left
 * search-tree record (for corrupt pointer / bounds tests).
 */
function buildSyntheticMmdbWithRawData(
  dataRecord: Buffer,
  leftRecord: number,
  separatorSize = 16,
): Buffer {
  const nodeCount = 1;
  const recordSize = 24;
  const separator = Buffer.alloc(separatorSize, 0);
  const rightRecord = nodeCount;
  const tree = Buffer.from([
    (leftRecord >>> 16) & 0xff,
    (leftRecord >>> 8) & 0xff,
    leftRecord & 0xff,
    (rightRecord >>> 16) & 0xff,
    (rightRecord >>> 8) & 0xff,
    rightRecord & 0xff,
  ]);
  const marker = Buffer.from([
    0xab, 0xcd, 0xef,
    ...Buffer.from("MaxMind.com", "ascii"),
  ]);
  const metadata = mmdbEncodeMap([
    ["node_count", mmdbEncodeUint32(nodeCount)],
    ["record_size", mmdbEncodeUint16(recordSize)],
    ["ip_version", mmdbEncodeUint16(4)],
    ["database_type", mmdbEncodeString("GeoLite2-City")],
    ["binary_format_major_version", mmdbEncodeUint16(2)],
    ["binary_format_minor_version", mmdbEncodeUint16(0)],
  ]);
  return Buffer.concat([tree, separator, dataRecord, marker, metadata]);
}

interface SocksRecordedRequest {
  atyp: number;
  host: string;
  port: number;
  rawAddress: Buffer;
}

async function startFakeSocks5Server(): Promise<{
  port: number;
  requests: SocksRecordedRequest[];
  connections: () => number;
  close: () => Promise<void>;
}> {
  const requests: SocksRecordedRequest[] = [];
  let connectionCount = 0;
  const server = net.createServer((socket) => {
    connectionCount += 1;
    let buf = Buffer.alloc(0);
    let stage = 0;
    socket.on("data", (chunk: Buffer) => {
      buf = Buffer.concat([buf, chunk]);
      if (stage === 0) {
        if (buf.length < 2) return;
        const methodCount = buf[1]!;
        if (buf.length < 2 + methodCount) return;
        buf = buf.subarray(2 + methodCount);
        socket.write(Buffer.from([0x05, 0x00]));
        stage = 1;
      }
      if (stage === 1) {
        if (buf.length < 5) return;
        const atyp = buf[3]!;
        let host = "";
        let offset = 4;
        let rawAddress = Buffer.alloc(0);
        let parsed = false;
        if (atyp === 0x01) {
          if (buf.length < 4 + 4 + 2) return;
          rawAddress = Buffer.from(buf.subarray(4, 8));
          host = Array.from(rawAddress).join(".");
          offset = 8;
          parsed = true;
        } else if (atyp === 0x04) {
          if (buf.length < 4 + 16 + 2) return;
          rawAddress = Buffer.from(buf.subarray(4, 20));
          host = rawAddress.toString("hex");
          offset = 20;
          parsed = true;
        } else if (atyp === 0x03) {
          const len = buf[4]!;
          if (buf.length < 4 + 1 + len + 2) return;
          rawAddress = Buffer.from(buf.subarray(5, 5 + len));
          host = rawAddress.toString("utf-8");
          offset = 5 + len;
          parsed = true;
        }
        if (!parsed) return;
        const port = buf.readUInt16BE(offset);
        requests.push({ atyp, host, port, rawAddress });
        buf = buf.subarray(offset + 2);
        stage = 2;
        socket.write(Buffer.from([0x05, 0x00, 0x00, 0x01, 0, 0, 0, 0, 0, 0]));
      }
      if (stage === 2) {
        const headerEnd = buf.indexOf("\r\n\r\n");
        if (headerEnd >= 0) {
          stage = 3;
          const body = "198.51.100.42";
          socket.end(
            `HTTP/1.1 200 OK\r\nContent-Length: ${body.length}\r\nConnection: close\r\n\r\n${body}`,
          );
        }
      }
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const addr = server.address();
  assert.ok(addr && typeof addr !== "string");
  return {
    port: addr.port,
    requests,
    connections: () => connectionCount,
    close: () => new Promise<void>((resolve) => server.close(() => resolve())),
  };
}

async function startCoalescingSocks5Server(payload: Buffer): Promise<{
  port: number;
  close: () => Promise<void>;
}> {
  const sockets = new Set<net.Socket>();
  const server = net.createServer((socket) => {
    sockets.add(socket);
    socket.on("close", () => sockets.delete(socket));
    let buf = Buffer.alloc(0);
    let stage = 0;
    socket.on("data", (chunk: Buffer) => {
      buf = Buffer.concat([buf, chunk]);
      if (stage === 0) {
        if (buf.length < 2) return;
        const methodCount = buf[1]!;
        if (buf.length < 2 + methodCount) return;
        buf = buf.subarray(2 + methodCount);
        socket.write(Buffer.from([0x05, 0x00]));
        stage = 1;
      }
      if (stage === 1) {
        if (buf.length < 5) return;
        const atyp = buf[3]!;
        let need = 0;
        if (atyp === 0x01) {
          need = 4 + 4 + 2;
        } else if (atyp === 0x04) {
          need = 4 + 16 + 2;
        } else if (atyp === 0x03) {
          if (buf.length < 5) return;
          need = 4 + 1 + buf[4]! + 2;
        } else {
          return;
        }
        if (buf.length < need) return;
        buf = buf.subarray(need);
        stage = 2;
        const reply = Buffer.from([0x05, 0x00, 0x00, 0x01, 0, 0, 0, 0, 0, 0]);
        // Coalesce the SOCKS5 reply and the payload into a single write so
        // the client receives trailing bytes together with the handshake.
        socket.write(Buffer.concat([reply, payload]));
      }
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const addr = server.address();
  assert.ok(addr && typeof addr !== "string");
  return {
    port: addr.port,
    close: () =>
      new Promise<void>((resolve) => {
        for (const socket of sockets) {
          socket.destroy();
        }
        server.close(() => resolve());
      }),
  };
}

interface MockCdpHandle extends CdpSessionLike {
  calls: Array<{ method: string; params?: Record<string, unknown> }>;
  inputEvents: Array<{ method: string; params: Record<string, unknown> }>;
  queries: Array<{ steps: SelectorStep[] }>;
  hitTests: Array<{ steps: SelectorStep[]; x: number; y: number; hit: boolean }>;
  platform: string;
  setScrollY(y: number): void;
  getScrollY(): number;
  emit(event: string, payload?: unknown): void;
}

interface MockCdpOptions {
  platform?: string;
  query?: (
    steps: SelectorStep[],
    cdp: MockCdpHandle,
  ) => Partial<ElementTargetInfo> | null;
  hitTest?: (steps: SelectorStep[], x: number, y: number) => boolean;
  selectOption?: (
    steps: SelectorStep[],
    spec: { values?: string[]; labels?: string[]; indices?: number[] },
  ) => { values?: string[]; error?: string };
  onInput?: (method: string, params: Record<string, unknown>) => void;
  inputError?: boolean;
}

function extractJsonConst(expression: string, name: string): unknown {
  const marker = `const ${name} = `;
  const start = expression.indexOf(marker);
  if (start < 0) {
    return null;
  }
  const valueStart = start + marker.length;
  const end = expression.indexOf(";\n", valueStart);
  const raw = end >= 0 ? expression.slice(valueStart, end) : expression.slice(valueStart);
  try {
    return JSON.parse(raw.trim());
  } catch {
    return null;
  }
}

function makeMockCdp(options: MockCdpOptions = {}): MockCdpHandle {
  const calls: Array<{ method: string; params?: Record<string, unknown> }> = [];
  const listeners = new Map<string, Array<(...args: unknown[]) => void>>();
  const inputEvents: Array<{ method: string; params: Record<string, unknown> }> = [];
  const queries: Array<{ steps: SelectorStep[] }> = [];
  const hitTests: Array<{
    steps: SelectorStep[];
    x: number;
    y: number;
    hit: boolean;
  }> = [];
  let nextCtxId = 100;
  let scrollY = 0;

  const cdp: MockCdpHandle = {
    calls,
    inputEvents,
    queries,
    hitTests,
    platform: options.platform ?? "Win32",
    setScrollY(y: number) {
      scrollY = y;
    },
    getScrollY() {
      return scrollY;
    },
    on(event, fn) {
      const arr = listeners.get(event) ?? [];
      arr.push(fn);
      listeners.set(event, arr);
    },
    emit(event, payload) {
      for (const fn of listeners.get(event) ?? []) {
        fn(payload);
      }
    },
    async send(method, params) {
      calls.push({ method, params });
      if (method === "Page.getFrameTree") {
        return { frameTree: { frame: { id: "FRAME-1" } } };
      }
      if (method === "Page.createIsolatedWorld") {
        nextCtxId += 1;
        return { executionContextId: nextCtxId };
      }
      if (method.startsWith("Input.")) {
        if (options.inputError) {
          throw new Error(`${method} not implemented by mock CDP`);
        }
        const eventParams = params ?? {};
        inputEvents.push({ method, params: eventParams });
        if (
          method === "Input.dispatchMouseEvent" &&
          eventParams.type === "mouseWheel"
        ) {
          scrollY += Number(eventParams.deltaY ?? 0);
        }
        options.onInput?.(method, eventParams);
        return {};
      }
      if (method === "Runtime.evaluate") {
        const expr = String(params?.expression ?? "");
        if (expr.includes("cb:platform")) {
          return { result: { value: cdp.platform } };
        }
        if (expr.includes("cb:hitTest")) {
          const steps = (extractJsonConst(expr, "steps") ?? []) as SelectorStep[];
          const x = Number(/const x = ([^;]+);/.exec(expr)?.[1]);
          const y = Number(/const y = ([^;]+);/.exec(expr)?.[1]);
          const hit = options.hitTest ? options.hitTest(steps, x, y) : true;
          hitTests.push({ steps, x, y, hit });
          return { result: { value: hit } };
        }
        if (expr.includes("cb:selectOption")) {
          const steps = (extractJsonConst(expr, "steps") ?? []) as SelectorStep[];
          const spec = (extractJsonConst(expr, "spec") ?? {}) as {
            values?: string[];
            labels?: string[];
            indices?: number[];
          };
          const res = options.selectOption
            ? options.selectOption(steps, spec)
            : { values: [] };
          return { result: { value: res } };
        }
        if (expr.includes("cb:query")) {
          const steps = (extractJsonConst(expr, "steps") ?? []) as SelectorStep[];
          queries.push({ steps });
          const custom = options.query ? options.query(steps, cdp) : null;
          const joined = JSON.stringify(steps);
          let base: ElementTargetInfo;
          if (joined.includes("#offscreen")) {
            const top = 1200 - scrollY;
            const inViewport = top >= 0 && top <= 720;
            base = {
              found: true,
              visible: true,
              editable: false,
              enabled: true,
              checked: false,
              isInput: false,
              inputType: "",
              inViewport,
              centerHit: inViewport,
              tagName: "BUTTON",
              rect: { x: 200, y: top, width: 120, height: 40 },
              viewport: { width: 1280, height: 720 },
            };
          } else if (joined.includes("#src")) {
            base = {
              found: true,
              visible: true,
              editable: false,
              enabled: true,
              checked: false,
              isInput: false,
              inputType: "",
              inViewport: true,
              centerHit: true,
              tagName: "DIV",
              rect: { x: 200, y: 200, width: 80, height: 40 },
              viewport: { width: 1280, height: 720 },
            };
          } else if (joined.includes("#dst")) {
            base = {
              found: true,
              visible: true,
              editable: false,
              enabled: true,
              checked: false,
              isInput: false,
              inputType: "",
              inViewport: true,
              centerHit: true,
              tagName: "DIV",
              rect: { x: 500, y: 300, width: 100, height: 50 },
              viewport: { width: 1280, height: 720 },
            };
          } else {
            base = {
              found: true,
              visible: true,
              editable: true,
              enabled: true,
              checked: false,
              isInput: true,
              inputType: "text",
              inViewport: true,
              centerHit: true,
              tagName: "INPUT",
              rect: { x: 100, y: 150, width: 220, height: 36 },
              viewport: { width: 1280, height: 720 },
            };
          }
          return { result: { value: { ...base, ...(custom ?? {}) } } };
        }
        return { result: { value: undefined } };
      }
      return {};
    },
  };
  return cdp;
}

function makeTestPlaywrightPage(log: string[], cdp?: CdpSessionLike) {
  const makeLocator = (label: string) => ({
    async boundingBox() {
      return { x: 100, y: 150, width: 220, height: 36 };
    },
    async click() {
      log.push(`origLocClick:${label}`);
    },
    async fill(value: string) {
      log.push(`origLocFill:${label}:${value}`);
    },
    async type(text: string) {
      log.push(`origLocType:${label}:${text}`);
    },
    async check() {
      log.push(`origLocCheck:${label}`);
    },
    async uncheck() {
      log.push(`origLocUncheck:${label}`);
    },
    async selectOption(values?: unknown, opts?: Record<string, unknown>) {
      log.push(`origLocSelect:${label}:${String(values)}:${JSON.stringify(opts ?? {})}`);
      return ["fallback"];
    },
    locator(selector: string) {
      log.push(`chainLocator:${selector}`);
      return makeLocator(`${label}>${selector}`);
    },
    filter(opts?: Record<string, unknown>) {
      log.push(`chainFilter:${String(opts?.hasText ?? "")}`);
      return makeLocator(`${label}:filter`);
    },
    first() {
      log.push("chainFirst");
      return makeLocator(`${label}:first`);
    },
    last() {
      log.push("chainLast");
      return makeLocator(`${label}:last`);
    },
    nth(index: number) {
      log.push(`chainNth:${index}`);
      return makeLocator(`${label}:nth(${index})`);
    },
  });
  return {
    mouse: {
      async move(x: number, y: number) {
        log.push(`move:${x},${y}`);
      },
      async down() {
        log.push("down");
      },
      async up() {
        log.push("up");
      },
      async click(x: number, y: number) {
        log.push(`rawClick:${x},${y}`);
      },
      async wheel(_dx: number, dy: number) {
        log.push(`wheel:${dy}`);
      },
    },
    keyboard: {
      async down(key: string) {
        log.push(`kd:${key}`);
      },
      async up(key: string) {
        log.push(`ku:${key}`);
      },
      async press(key: string) {
        log.push(`kp:${key}`);
      },
      async type(text: string) {
        log.push(`rawType:${text}`);
      },
    },
    async click(selector: string) {
      log.push(`origClick:${selector}`);
    },
    async dblclick(selector: string) {
      log.push(`origDbl:${selector}`);
    },
    async hover(selector: string) {
      log.push(`origHover:${selector}`);
    },
    async fill(selector: string, value: string) {
      log.push(`origFill:${selector}:${value}`);
    },
    async type(selector: string, text: string) {
      log.push(`origType:${selector}:${text}`);
    },
    async press(selector: string, key: string) {
      log.push(`origPress:${selector}:${key}`);
    },
    async check(selector: string) {
      log.push(`origCheck:${selector}`);
    },
    async uncheck(selector: string) {
      log.push(`origUncheck:${selector}`);
    },
    async selectOption(
      selector: string,
      values?: unknown,
      opts?: Record<string, unknown>,
    ) {
      log.push(`origSelect:${selector}:${String(values)}:${JSON.stringify(opts ?? {})}`);
      return ["fallback"];
    },
    async dragAndDrop(source: string, target: string) {
      log.push(`origDrag:${source}:${target}`);
    },
    locator(selector: string) {
      return makeLocator(selector);
    },
    ...(cdp
      ? {
          context() {
            return {
              async newCDPSession() {
                return cdp;
              },
            };
          },
        }
      : {}),
    async goto(url: string) {
      log.push(`goto:${url}`);
      return null;
    },
  };
}

function makeTestPuppeteerPage(log: string[], cdp?: CdpSessionLike) {
  return {
    mouse: {
      async move(x: number, y: number) {
        log.push(`move:${x},${y}`);
      },
      async down() {
        log.push("down");
      },
      async up() {
        log.push("up");
      },
      async click(x: number, y: number) {
        log.push(`rawClick:${x},${y}`);
      },
      async wheel(opts?: { deltaX?: number; deltaY?: number }) {
        log.push(`wheel:${opts?.deltaY ?? 0}`);
      },
    },
    keyboard: {
      async down(key: string) {
        log.push(`kd:${key}`);
      },
      async up(key: string) {
        log.push(`ku:${key}`);
      },
      async type(text: string) {
        log.push(`rawType:${text}`);
      },
    },
    async click(selector: string) {
      log.push(`origClick:${selector}`);
    },
    async hover(selector: string) {
      log.push(`origHover:${selector}`);
    },
    async type(selector: string, text: string) {
      log.push(`origType:${selector}:${text}`);
    },
    async $(_selector: string) {
      return {
        async boundingBox() {
          return { x: 100, y: 150, width: 220, height: 36 };
        },
      };
    },
    ...(cdp
      ? {
          async createCDPSession() {
            return cdp;
          },
        }
      : {}),
  };
}

// ---------------------------------------------------------------------------
// 1. Seed persistence, validation, and override
// ---------------------------------------------------------------------------

describe("profiles & seed persistence", () => {
  it("validates 5-digit seed boundaries", () => {
    assert.equal(isValidSeedText("10000"), true);
    assert.equal(isValidSeedText("99999"), true);
    assert.equal(isValidSeedText("42424"), true);
    assert.equal(isValidSeedText("09999"), false);
    assert.equal(isValidSeedText("9999"), false);
    assert.equal(isValidSeedText("100000"), false);
    assert.equal(isValidSeedText("42a24"), false);
    assert.equal(isValidSeedText(""), false);
  });

  it("generates seeds in 10000..99999 and persists atomically", () => {
    const dir = makeTempDir();
    try {
      for (let i = 0; i < 20; i += 1) {
        const s = generateSeed();
        assert.ok(Number.isInteger(s) && s >= SEED_MIN && s <= SEED_MAX);
      }

      assert.equal(readSeed(dir), null);
      const writtenPath = writeSeed(dir, 54321);
      assert.equal(writtenPath, path.join(dir, SEED_FILE));
      assert.equal(fs.readFileSync(writtenPath, "ascii"), "54321\n");
      assert.equal(readSeed(dir), 54321);

      // No leftover .tmp files
      const entries = fs.readdirSync(dir);
      assert.deepEqual(entries, [SEED_FILE]);

      assert.throws(() => writeSeed(dir, 9999), RangeError);
      assert.throws(() => writeSeed(dir, 100000), RangeError);
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });

  it("reuses persisted seed and respects explicit override without mutating disk", () => {
    const dir = makeTempDir();
    try {
      // Explicit seed on fresh dir does NOT create .cloakbrowser-seed
      assert.equal(resolveSeed(dir, "77777"), "77777");
      assert.equal(fs.existsSync(path.join(dir, SEED_FILE)), false);

      // Implicit resolve creates and persists a seed, then reuses it
      const first = resolveSeed(dir);
      assert.equal(isValidSeedText(first), true);
      assert.equal(resolveSeed(dir), first);

      // Explicit override does NOT modify stored seed
      assert.equal(resolveSeed(dir, 12345), "12345");
      assert.equal(resolveSeed(dir), first);

      // Corrupt seed file is ignored and replaced
      fs.writeFileSync(path.join(dir, SEED_FILE), "not-a-seed\n", "utf-8");
      assert.equal(readSeed(dir), null);
      const regenerated = resolveSeed(dir);
      assert.equal(isValidSeedText(regenerated), true);
      assert.equal(readSeed(dir), Number(regenerated));
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });
});

// ---------------------------------------------------------------------------
// 2. Proxy URL normalization & routing
// ---------------------------------------------------------------------------

describe("proxy normalization and routing", () => {
  it("normalizes HTTP/HTTPS/SOCKS5 credentials, reserved chars, and IPv6", () => {
    assert.equal(
      normalizeProxyUrl("proxy.example:8080"),
      "http://proxy.example:8080",
    );
    assert.equal(
      normalizeProxyUrl("http://user:p@ss#1:2@proxy.example:8080"),
      "http://user:p%40ss%231%3A2@proxy.example:8080",
    );
    assert.equal(
      normalizeProxyUrl("http://user:p%40ss@proxy.example:8080"),
      "http://user:p%40ss@proxy.example:8080",
    );
    assert.equal(
      normalizeProxyUrl("socks5://alice:s3cr@t@[2001:db8::1]:1080"),
      "socks5://alice:s3cr%40t@[2001:db8::1]:1080",
    );
    assert.equal(
      normalizeProxyUrl("socks5h://[::1]:1080"),
      "socks5h://[::1]:1080",
    );
  });

  it("routes plain HTTP proxies to Playwright dict and SOCKS5/auth proxies to Chrome args", () => {
    const plain = resolveProxy("http://proxy.local:8080", "localhost,127.0.0.1");
    assert.deepEqual(plain.playwrightProxy, {
      server: "http://proxy.local:8080",
      bypass: "localhost,127.0.0.1",
    });
    assert.deepEqual(plain.chromeArgs, []);

    const authStr = resolveProxy("http://u:p@ss@proxy.local:8080", ".internal");
    assert.equal(authStr.playwrightProxy, undefined);
    assert.deepEqual(authStr.chromeArgs, [
      "--proxy-server=http://u:p%40ss@proxy.local:8080",
      "--proxy-bypass-list=.internal",
    ]);

    const socksObj = resolveProxy({
      server: "socks5://127.0.0.1:1080",
      bypass: "localhost",
    });
    assert.equal(socksObj.playwrightProxy, undefined);
    assert.deepEqual(socksObj.chromeArgs, [
      "--proxy-server=socks5://127.0.0.1:1080",
      "--proxy-bypass-list=localhost",
    ]);

    const objWithCreds = resolveProxy({
      server: "http://[2001:db8::2]:3128",
      username: "admin",
      password: "a:b@c",
      bypass: "127.0.0.1",
    });
    assert.equal(objWithCreds.playwrightProxy, undefined);
    assert.deepEqual(objWithCreds.chromeArgs, [
      "--proxy-server=http://admin:a%3Ab%40c@[2001:db8::2]:3128",
      "--proxy-bypass-list=127.0.0.1",
    ]);

    // Puppeteer always routes via Chrome args
    assert.deepEqual(
      resolvePuppeteerProxyArgs("http://proxy.local:8080", "localhost"),
      ["--proxy-server=http://proxy.local:8080", "--proxy-bypass-list=localhost"],
    );
  });
});

// ---------------------------------------------------------------------------
// 3. Fontconfig isolation
// ---------------------------------------------------------------------------

describe("fontconfig isolation", () => {
  it("generates Windows-only fontconfig with strong generic CSS aliases and no Linux leaks", () => {
    const dir = makeTempDir();
    try {
      const emptyDir = path.join(dir, "empty");
      fs.mkdirSync(emptyDir);
      assert.equal(hasWindowsFontFiles(emptyDir), false);
      assert.deepEqual(
        setupFontconfigEnv({ platform: "windows", windowsFontsDir: emptyDir }),
        {},
      );

      const winFonts = path.join(dir, "winfonts");
      fs.mkdirSync(path.join(winFonts, "sub"), { recursive: true });
      fs.writeFileSync(path.join(winFonts, "sub", "arial.ttf"), "fake-ttf");
      assert.equal(hasWindowsFontFiles(winFonts), true);

      const confPath = path.join(dir, "windows.conf");
      const cacheDir = path.join(dir, "cache");
      const env = setupFontconfigEnv({
        platform: "windows",
        windowsFontsDir: winFonts,
        configPath: confPath,
        cacheDir,
        runFcCache: false,
      });

      assert.equal(env.FONTCONFIG_FILE, path.resolve(confPath));
      const xml = fs.readFileSync(confPath, "utf-8");
      assert.equal(xml, renderWindowsFontconfig(winFonts, cacheDir));
      assert.ok(xml.includes(`<dir>${path.resolve(winFonts)}</dir>`));
      assert.ok(!xml.includes("/etc/fonts/fonts.conf"), "must not include Linux system fonts");

      const expectedAliases = [
        "sans", "sans-serif", "serif", "mono", "monospace",
        "cursive", "fantasy", "system", "system-ui",
        "ui-sans-serif", "ui-serif", "ui-monospace", "emoji",
      ];
      for (const family of expectedAliases) {
        assert.ok(
          xml.includes(`<alias binding="strong">\n    <family>${family}</family>`),
          `missing strong alias for ${family}`,
        );
      }
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });

  it("generates macOS fontconfig rejecting crosextra and skips Linux", () => {
    const dir = makeTempDir();
    try {
      const confPath = path.join(dir, "macos.conf");
      const cacheDir = path.join(dir, "cache");
      const env = setupFontconfigEnv({
        platform: "macos",
        configPath: confPath,
        cacheDir,
      });
      assert.equal(env.FONTCONFIG_FILE, path.resolve(confPath));
      const xml = fs.readFileSync(confPath, "utf-8");
      assert.equal(xml, renderMacosFontconfig(cacheDir));
      assert.ok(xml.includes("<glob>/usr/share/fonts/truetype/crosextra/*</glob>"));
      assert.ok(xml.includes("<rejectfont>"));

      assert.deepEqual(setupFontconfigEnv({ platform: "linux" }), {});
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });
});

// ---------------------------------------------------------------------------
// 4. Widevine hint seeding
// ---------------------------------------------------------------------------

describe("widevine CDM hint seeding", () => {
  it("seeds Linux hint file when CDM manifest exists and honors disable env", () => {
    const dir = makeTempDir();
    try {
      const binDir = path.join(dir, "bin");
      const profileDir = path.join(dir, "profile");
      const cdmDir = path.join(binDir, "WidevineCdm");
      fs.mkdirSync(cdmDir, { recursive: true });
      fs.mkdirSync(profileDir, { recursive: true });
      const binPath = makeFakeBinary(binDir);

      // Missing manifest.json -> false
      assert.equal(
        seedWidevineHint(profileDir, binPath, { env: {}, platform: "linux" }),
        false,
      );

      fs.writeFileSync(path.join(cdmDir, "manifest.json"), '{"version":"4.10"}');

      // Disabled via env -> false
      assert.equal(
        seedWidevineHint(profileDir, binPath, {
          env: { CLOAKBROWSER_WIDEVINE: "0" },
          platform: "linux",
        }),
        false,
      );

      // Non-Linux -> false
      assert.equal(
        seedWidevineHint(profileDir, binPath, { env: {}, platform: "darwin" }),
        false,
      );

      // Linux + manifest -> true and writes exact JSON
      assert.equal(
        seedWidevineHint(profileDir, binPath, { env: {}, platform: "linux" }),
        true,
      );
      const hintPath = path.join(
        profileDir,
        "WidevineCdm",
        "latest-component-updated-widevine-cdm",
      );
      assert.equal(
        fs.readFileSync(hintPath, "utf-8"),
        JSON.stringify({ Path: path.resolve(cdmDir) }),
      );
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });
});

// ---------------------------------------------------------------------------
// 5. Persona generation determinism & coherence
// ---------------------------------------------------------------------------

describe("deterministic persona generator", () => {
  it("produces deterministic, coherent personas across platforms", () => {
    const p1 = generatePersona(42424, "windows");
    const p2 = generatePersona("42424", "windows");
    assert.deepEqual(p1, p2);

    assert.equal(p1.platform, "windows");
    assert.equal(p1.navigatorPlatform, "Win32");
    assert.equal(p1.screen.availWidth, p1.screen.width);
    assert.equal(
      p1.screen.availHeight,
      p1.screen.height - p1.screen.taskbarHeight,
    );
    assert.equal(p1.window.outerHeight, Math.max(300, p1.screen.height - p1.screen.taskbarHeight));
    assert.equal(p1.window.innerHeight, Math.max(200, p1.window.outerHeight - 121));
    assert.ok(p1.gpu.webglRenderer.includes("Direct3D11"));
    assert.ok(p1.fonts.length >= 5);
    assert.ok(p1.voices.length >= 2);
    assert.ok(personaSummary(p1).includes("windows seed=42424"));

    const mac = generatePersona(42424, "macos");
    assert.equal(mac.navigatorPlatform, "MacIntel");
    assert.equal(mac.gpu.webglVendor, "Google Inc. (Apple)");
    assert.ok(mac.gpu.webglRenderer.includes("ANGLE Metal Renderer: Apple"));
    assert.equal(mac.screen.taskbarHeight, 30);

    const linux = generatePersona(42424, "linux");
    assert.equal(linux.navigatorPlatform, "Linux x86_64");
    assert.equal(linux.screen.taskbarHeight, 0);

    // Different seeds should vary across a small batch
    const renderers = new Set(
      [10001, 20002, 30003, 40004, 50005, 60006, 70007].map(
        (s) => generatePersona(s, "windows").gpu.model,
      ),
    );
    assert.ok(renderers.size >= 2);
  });

  it("populates deterministic rich v2 persona fields with cross-domain coherence", () => {
    const expectedNew = [
      "webgpu",
      "mediaDevices",
      "battery",
      "network",
      "bluetooth",
      "storageQuota",
      "clientHints",
      "audioProfile",
      "canvasProfile",
    ] as const;
    for (const [plat, chPlat, arch] of [
      ["windows", "Windows", "x86"],
      ["macos", "macOS", "arm"],
      ["linux", "Linux", "x86"],
    ] as const) {
      const p1 = generatePersona("55555", plat);
      const p2 = generatePersona("55555", plat);
      assert.deepEqual(p1, p2, "rich v2 persona must be deterministic");
      for (const key of expectedNew) {
        assert.ok(key in p1, `missing v2 persona field ${key}`);
      }
      assert.equal(p1.webgpu.vendor, p1.gpu.vendorKey);
      assert.equal(p1.webgpu.device, p1.gpu.model);
      assert.equal(typeof p1.webgpu.maxTexture2d, "number");
      assert.ok(p1.webgpu.maxTexture2d >= 16384);
      assert.equal(Object.hasOwn(p1.webgpu, "maxTexture2D"), false);
      assert.equal(p1.clientHints.platform, chPlat);
      assert.equal(p1.clientHints.architecture, arch);
      assert.ok(p1.clientHints.brands.length > 0);
      assert.ok(p1.clientHints.fullVersionList.length > 0);
      const kinds = new Set(p1.mediaDevices.map((d) => d.kind));
      assert.deepEqual(
        kinds,
        new Set(["audioinput", "audiooutput", "videoinput"]),
      );
      assert.ok(p1.battery.level >= 0 && p1.battery.level <= 1);
      assert.ok(p1.network.downlink > 0);
      assert.equal(typeof p1.bluetooth.available, "boolean");
      assert.ok(p1.storageQuota.quotaBytes > p1.storageQuota.usageBytes);
      assert.ok([44100, 48000].includes(p1.audioProfile.sampleRate));
      assert.ok(p1.canvasProfile.seedHash.length > 0);
    }
  });

  it("keeps schema v1 datasets backwards-compatible with fallback rich fields", () => {
    const dir = makeTempDir();
    try {
      const v1Path = path.join(dir, "v1.json");
      const v1Data = {
        schema_version: 1,
        platforms: {
          windows: {
            major_version: 159,
            user_agent:
              "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/159.0.0.0",
            navigator_platform: "Win32",
            screens: [[1920, 1080]],
            taskbar_heights: [48],
            dprs: [1],
            hardware_concurrency: [8],
            device_memory: [16],
            gpus: { intel: [["Intel(R) UHD Graphics 630", "0x00003E9B"]] },
            gpu_vendor_weights: { intel: 1.0 },
            fonts: [
              "Arial",
              "Segoe UI",
              "Calibri",
              "Tahoma",
              "Verdana",
              "Consolas",
            ],
            voices: [
              { name: "Microsoft David", lang: "en-US", local: true },
            ],
            locale_profiles: [
              {
                locale: "en-US",
                languages: ["en-US", "en"],
                timezone: "America/New_York",
              },
            ],
          },
        },
      };
      fs.writeFileSync(v1Path, JSON.stringify(v1Data));
      const p = generatePersona("12345", "windows", { datasetPath: v1Path });
      assert.equal(p.gpu.model, "Intel(R) UHD Graphics 630");
      assert.equal(p.webgpu.vendor, "intel");
      assert.equal(p.webgpu.device, p.gpu.model);
      assert.equal(p.clientHints.platform, "Windows");
      assert.ok(p.mediaDevices.some((d) => d.kind === "audioinput"));
      assert.ok(p.storageQuota.quotaBytes > p.storageQuota.usageBytes);
      assert.ok(p.canvasProfile.seedHash.length > 0);
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });
});

// ---------------------------------------------------------------------------
// 6. Offline pure-JS MMDB v2 GeoIP reader
// ---------------------------------------------------------------------------

describe("offline GeoIP MMDB v2 reader", () => {
  it("reads timezone, country, and locale from a local MMDB file with zero network calls", () => {
    const dir = makeTempDir();
    try {
      const dbPath = path.join(dir, "test-city.mmdb");
      fs.writeFileSync(dbPath, buildSyntheticMmdbV2());

      const reader = MmdbReader.open(dbPath);
      assert.equal(reader.metadata.recordSize, 24);
      assert.equal(reader.metadata.nodeCount, 1);

      const hit = resolveGeoipFromDb("8.8.8.8", dbPath);
      assert.deepEqual(hit, {
        ip: "8.8.8.8",
        timezone: "Europe/Berlin",
        locale: "de-DE",
        countryIsoCode: "DE",
      });

      const miss = resolveGeoipFromDb("203.0.113.5", dbPath);
      assert.deepEqual(miss, {
        ip: "203.0.113.5",
        timezone: null,
        locale: null,
        countryIsoCode: null,
      });

      assert.throws(() => resolveGeoipFromDb("not-an-ip", dbPath));
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });

  it("supports explicit opt-in resolveExitIp against a caller-supplied endpoint", async () => {
    const server = http.createServer((_req, res) => {
      res.writeHead(200, { "content-type": "application/json" });
      res.end(JSON.stringify({ ip: "198.51.100.7" }));
    });
    await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
    try {
      const addr = server.address();
      assert.ok(addr && typeof addr !== "string");
      const ip = await resolveExitIp({
        echoUrl: `http://127.0.0.1:${addr.port}/ip`,
        timeoutMs: 3000,
      });
      assert.equal(ip, "198.51.100.7");
    } finally {
      await new Promise<void>((resolve) => server.close(() => resolve()));
    }
  });

  it("rejects MMDB pointer cycles, separator pointers, and out-of-bounds reads", () => {
    const dir = makeTempDir();
    try {
      // Data section offset 0 is a pointer to itself -> pointer cycle.
      const cyclePath = path.join(dir, "cycle.mmdb");
      const cycleDb = buildSyntheticMmdbWithRawData(
        mmdbEncodePointer(0),
        1 + 16,
      );
      fs.writeFileSync(cyclePath, cycleDb);
      const cycleReader = MmdbReader.open(cyclePath);
      assert.throws(() => cycleReader.get("8.8.8.8"), /pointer cycle/i);

      // Data-section pointer into the 16-byte separator must be rejected.
      const separatorPath = path.join(dir, "separator.mmdb");
      const separatorDb = buildSyntheticMmdbWithRawData(
        mmdbEncodeMap([["country", mmdbEncodeMap([["iso_code", mmdbEncodeString("DE")]])]]),
        1 + 5,
      );
      fs.writeFileSync(separatorPath, separatorDb);
      const separatorReader = MmdbReader.open(separatorPath);
      assert.throws(
        () => separatorReader.get("8.8.8.8"),
        /data section pointer|separator/i,
      );

      // String claims 10 payload bytes but only 1 byte remains before metadata.
      const oobPath = path.join(dir, "oob.mmdb");
      const oobDb = buildSyntheticMmdbWithRawData(
        Buffer.from([(2 << 5) | 10]),
        1 + 16,
      );
      fs.writeFileSync(oobPath, oobDb);
      const oobReader = MmdbReader.open(oobPath);
      assert.throws(() => oobReader.get("8.8.8.8"), /out of bounds/i);
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });

  it("preserves coalesced payload bytes sent with SOCKS5 reply for HTTP and HTTPS tunnels", async () => {
    const body = "198.51.100.77";
    const httpResponse =
      `HTTP/1.1 200 OK\r\nContent-Length: ${body.length}\r\n` +
      `Connection: close\r\n\r\n${body}`;
    const httpProxy = await startCoalescingSocks5Server(
      Buffer.from(httpResponse, "ascii"),
    );
    try {
      const ip = await resolveExitIp({
        echoUrl: "http://127.0.0.1:8080/ip",
        proxy: `socks5://127.0.0.1:${httpProxy.port}`,
        timeoutMs: 3000,
      });
      assert.equal(ip, "198.51.100.77");
    } finally {
      await httpProxy.close();
    }

    // For HTTPS, leftover bytes coalesced with the SOCKS5 reply must be
    // unshifted back into the socket before tls.connect consumes them.
    const garbageProxy = await startCoalescingSocks5Server(
      Buffer.from("not-a-valid-tls-record", "ascii"),
    );
    try {
      await assert.rejects(
        () =>
          resolveExitIp({
            echoUrl: "https://echo.example/ip",
            proxy: `socks5://127.0.0.1:${garbageProxy.port}`,
            timeoutMs: 500,
          }),
        (err: unknown) => {
          assert.ok(err instanceof Error);
          assert.ok(
            !/timed out/i.test(err.message),
            `expected immediate TLS parse error, got: ${err.message}`,
          );
          return true;
        },
      );
    } finally {
      await garbageProxy.close();
    }
  });

  it("encodes literal IPv4/IPv6 SOCKS5 targets with proper ATYP and validates 255-byte limits", async () => {
    const socks = await startFakeSocks5Server();
    try {
      const viaV4 = await resolveExitIp({
        echoUrl: "http://127.0.0.1:8080/ip",
        proxy: `socks5://127.0.0.1:${socks.port}`,
        timeoutMs: 3000,
      });
      assert.equal(viaV4, "198.51.100.42");
      assert.equal(socks.requests.length, 1);
      assert.equal(socks.requests[0]!.atyp, 0x01);
      assert.equal(socks.requests[0]!.host, "127.0.0.1");
      assert.equal(socks.requests[0]!.port, 8080);

      const viaV6 = await resolveExitIp({
        echoUrl: "http://[::1]:8081/ip",
        proxy: `socks5h://127.0.0.1:${socks.port}`,
        timeoutMs: 3000,
      });
      assert.equal(viaV6, "198.51.100.42");
      assert.equal(socks.requests.length, 2);
      assert.equal(socks.requests[1]!.atyp, 0x04);
      assert.equal(socks.requests[1]!.rawAddress.length, 16);
      assert.equal(socks.requests[1]!.port, 8081);

      const before = socks.connections();
      await assert.rejects(
        () =>
          resolveExitIp({
            echoUrl: "http://127.0.0.1:80/ip",
            proxy: `socks5://${"u".repeat(256)}:p@127.0.0.1:${socks.port}`,
            timeoutMs: 1000,
          }),
        /255-byte limit/i,
      );
      assert.equal(
        socks.connections(),
        before,
        "oversized credentials must be rejected before connecting",
      );
    } finally {
      await socks.close();
    }
  });
});

// ---------------------------------------------------------------------------
// 7. Human planners + IsolatedWorld + Playwright & Puppeteer mocks
// ---------------------------------------------------------------------------

describe("human planners and isolated-world browser patchers", () => {
  it("plans deterministic Bezier mouse moves, overshoots, and click timing", () => {
    const rng1 = createRng(42);
    const rng2 = createRng(42);
    const stroke1 = planMouseStroke([10, 20], [420, 310], { rng: rng1 });
    const stroke2 = planMouseStroke([10, 20], [420, 310], { rng: rng2 });

    assert.deepEqual(stroke1, stroke2);
    assert.ok(stroke1.length >= 5);
    const last = stroke1[stroke1.length - 1]!;
    assert.equal(last.x, 420);
    assert.equal(last.y, 310);
    assert.ok(stroke1.every((pt) => pt.delayMs >= 1.0));

    // Force overshoot
    const cfgOvershoot: HumanConfig = resolveHumanConfig("default", {
      mouseOvershootChance: 1.0,
    });
    const moved = planMouseMove([0, 0], [500, 300], {
      cfg: cfgOvershoot,
      rng: createRng(7),
    });
    assert.ok(moved.length > stroke1.length);
    assert.equal(moved[moved.length - 1]!.x, 500);
    assert.equal(moved[moved.length - 1]!.y, 300);

    const timing = planClickTiming({ rng: createRng(9) });
    assert.ok(timing.aimDelayMs >= 15 && timing.aimDelayMs <= 500);
    assert.ok(timing.holdMs >= 20 && timing.holdMs <= 350);
  });

  it("plans log-normal typing with Shift symbols, VK codes, and mistypes", () => {
    assert.deepEqual(keyInfo("@"), {
      key: "@",
      code: "Digit2",
      vk: 50,
      needsShift: true,
      text: "@",
    });
    assert.deepEqual(keyInfo("a"), {
      key: "a",
      code: "KeyA",
      vk: 65,
      needsShift: false,
      text: "a",
    });

    const events = typingSchedule("Hi!", { rng: createRng(11) });
    assert.ok(events.some((e) => e.action === "down" && e.key === "Shift"));
    assert.ok(events.some((e) => e.action === "down" && e.key === "H" && e.shift));
    assert.ok(events.some((e) => e.action === "down" && e.key === "!" && e.vk === 49));
    assert.ok(events.some((e) => e.action === "up" && e.key === "Shift"));

    // Force mistype + Backspace correction
    const mistypeCfg = resolveHumanConfig("default", { mistypeChance: 1.0 });
    const withMistype = typingSchedule("ab", {
      cfg: mistypeCfg,
      rng: createRng(3),
    });
    assert.ok(
      withMistype.some((e) => e.action === "down" && e.key === "Backspace"),
      "expected Backspace correction on mistype",
    );
  });

  it("plans wheel scroll notches summing to deltaY", () => {
    const down = planScroll(450, { rng: createRng(5) });
    const sumDown = down.reduce((acc, n) => acc + n.deltaY, 0);
    assert.ok(Math.abs(sumDown - 450) < 0.1);
    assert.ok(down.length >= 4);

    const up = planScroll(-250, { rng: createRng(5) });
    const sumUp = up.reduce((acc, n) => acc + n.deltaY, 0);
    assert.ok(Math.abs(sumUp + 250) < 0.1);
  });

  it("uses CDP isolated world, natural cursor initialization, and CDP input dispatch", async () => {
    const directCdp = makeMockCdp();
    const world = new IsolatedWorld(directCdp);
    const id1 = await world.ensureContextId();
    const id2 = await world.ensureContextId();
    assert.equal(id1, id2);
    directCdp.emit("Runtime.executionContextsCleared");
    const id3 = await world.ensureContextId();
    assert.notEqual(id3, id1);
    assert.equal(
      directCdp.calls.filter((c) => c.method === "Page.createIsolatedWorld").length,
      2,
    );

    const pwCdp = makeMockCdp();
    const pwLog: string[] = [];
    const pwPage = makeTestPlaywrightPage(pwLog, pwCdp);
    const pwContext = {
      pages: () => [pwPage],
      async newPage() {
        return pwPage;
      },
      on() {},
    };
    const pwBrowser = {
      contexts: () => [pwContext],
      async newContext() {
        return pwContext;
      },
    };

    humanizeBrowser(pwBrowser, { seed: 42, sleep: false });
    await pwPage.click("#offscreen");
    await pwPage.locator("#email").fill("A!");

    assert.ok(
      pwCdp.calls.some((c) => c.method === "Page.createIsolatedWorld"),
      "Playwright humanizer must create an isolated world",
    );
    assert.ok(
      pwCdp.inputEvents.some(
        (e) =>
          e.method === "Input.dispatchMouseEvent" &&
          e.params.type === "mouseWheel",
      ),
      "offscreen target should trigger humanized CDP wheel scrolling",
    );
    assert.ok(pwCdp.getScrollY() > 0);

    const mouseMoves = pwCdp.inputEvents.filter(
      (e) =>
        e.method === "Input.dispatchMouseEvent" && e.params.type === "mouseMoved",
    );
    assert.ok(
      mouseMoves.length >= 10,
      "click/fill should generate multi-step Bezier mouse moves over CDP",
    );
    const firstMove = mouseMoves[0]!.params;
    assert.ok(
      Number(firstMove.x) >= 400 && Number(firstMove.x) <= 700,
      `first cursor x out of range: ${String(firstMove.x)}`,
    );
    assert.ok(
      Number(firstMove.y) >= 45 && Number(firstMove.y) <= 60,
      `first cursor y out of range: ${String(firstMove.y)}`,
    );
    assert.ok(!(Number(firstMove.x) === 0 && Number(firstMove.y) === 0));
    assert.ok(
      pwCdp.inputEvents.some(
        (e) =>
          e.method === "Input.dispatchMouseEvent" &&
          e.params.type === "mousePressed" &&
          e.params.button === "left" &&
          e.params.buttons === 1,
      ),
    );
    assert.ok(
      pwCdp.inputEvents.some(
        (e) =>
          e.method === "Input.dispatchMouseEvent" &&
          e.params.type === "mouseReleased" &&
          e.params.buttons === 0,
      ),
    );

    const keyDowns = pwCdp.inputEvents.filter(
      (e) =>
        e.method === "Input.dispatchKeyEvent" && e.params.type === "keyDown",
    );
    const shiftDown = keyDowns.find((e) => e.params.key === "Shift");
    assert.ok(
      shiftDown &&
        shiftDown.params.code === "ShiftLeft" &&
        shiftDown.params.windowsVirtualKeyCode === 16,
    );
    const aDown = keyDowns.find((e) => e.params.key === "A");
    assert.ok(
      aDown &&
        aDown.params.code === "KeyA" &&
        aDown.params.windowsVirtualKeyCode === 65 &&
        aDown.params.modifiers === 8 &&
        aDown.params.text === "A",
    );
    const bangDown = keyDowns.find((e) => e.params.key === "!");
    assert.ok(
      bangDown &&
        bangDown.params.code === "Digit1" &&
        bangDown.params.windowsVirtualKeyCode === 49 &&
        bangDown.params.modifiers === 8,
    );
    assert.ok(
      keyDowns.some(
        (e) =>
          e.params.key === "Control" &&
          e.params.code === "ControlLeft" &&
          e.params.windowsVirtualKeyCode === 17,
      ),
    );
    assert.ok(
      keyDowns.some((e) => e.params.key === "a" && e.params.modifiers === 2),
    );
    assert.ok(
      keyDowns.some(
        (e) =>
          e.params.key === "Backspace" &&
          e.params.windowsVirtualKeyCode === 8,
      ),
    );
    assert.ok(
      !pwLog.some(
        (e) =>
          e.startsWith("move:") ||
          e.startsWith("kd:") ||
          e.startsWith("ku:") ||
          e.startsWith("down") ||
          e.startsWith("up"),
      ),
      "CDP dispatch should not call raw input when available",
    );
    assert.ok(
      !pwLog.some(
        (e) => e.startsWith("origClick:") || e.startsWith("origLocFill:"),
      ),
    );

    // Also verify humanizePage is idempotent.
    humanizePage(pwPage, { seed: 42, sleep: false });
  });

  it("falls back to raw mouse/keyboard dispatch without CDP and when Input commands fail", async () => {
    const log: string[] = [];
    const page = makeTestPlaywrightPage(log);
    humanizePage(page, { seed: 42, sleep: false });
    await page.mouse.move(300, 400);
    await page.mouse.click(320, 420);
    await page.keyboard.type("A!");
    await page.locator("#email").fill("x");

    const firstMove = log.find((e) => e.startsWith("move:"));
    assert.ok(firstMove, "expected raw mouse fallback moves");
    const [mx, my] = firstMove!.slice(5).split(",").map(Number);
    assert.ok(mx! >= 400 && mx! <= 700);
    assert.ok(my! >= 45 && my! <= 60);
    assert.ok(!firstMove!.startsWith("move:0,0"));
    assert.ok(log.includes("down") && log.includes("up"));
    assert.ok(log.includes("kd:Shift"));
    assert.ok(log.includes("kd:A"));
    assert.ok(log.includes("kd:!"));
    assert.ok(log.includes("kd:Control"));
    assert.ok(log.includes("kd:Backspace"));
    assert.ok(log.includes("kd:x"));
    assert.ok(!log.some((e) => e.startsWith("origLocFill:")));

    // CDP session exists but rejects Input.* commands -> clean raw fallback.
    const failingCdp = makeMockCdp({ inputError: true });
    const log2: string[] = [];
    const page2 = makeTestPlaywrightPage(log2, failingCdp);
    humanizePage(page2, { seed: 7, sleep: false });
    await page2.mouse.move(250, 300);
    await page2.keyboard.type("z");
    assert.ok(
      log2.some((e) => e.startsWith("move:")),
      "should fall back to raw mouse moves when CDP Input fails",
    );
    assert.ok(log2.includes("kd:z"));
    assert.ok(log2.includes("ku:z"));
  });

  it("uses browser navigator.platform for fill select-all (Meta+a on Mac, Control+a elsewhere)", async () => {
    const runFill = async (platform: string): Promise<string[]> => {
      const cdp = makeMockCdp({ platform });
      const log: string[] = [];
      const page = makeTestPlaywrightPage(log, cdp);
      humanizePage(page, { seed: 11, sleep: false });
      await page.fill("#email", "ok");
      return cdp.inputEvents
        .filter(
          (e) =>
            e.method === "Input.dispatchKeyEvent" &&
            e.params.type === "keyDown",
        )
        .map((e) => `${String(e.params.key)}:${String(e.params.modifiers)}`);
    };

    const macDowns = await runFill("MacIntel");
    assert.ok(
      macDowns.includes("Meta:4"),
      `Mac browser platform must use Meta+a: ${macDowns.join(",")}`,
    );
    assert.ok(macDowns.includes("a:4"));
    assert.ok(!macDowns.some((k) => k.startsWith("Control:")));

    const winDowns = await runFill("Win32");
    assert.ok(winDowns.includes("Control:2"));
    assert.ok(winDowns.includes("a:2"));
    assert.ok(!winDowns.some((k) => k.startsWith("Meta:")));
  });

  it("enforces Playwright actionability and retries/rejects occluded hit targets", async () => {
    const cdp = makeMockCdp({
      query: (steps) => {
        const selector = steps[0]?.selector ?? "";
        if (selector === "#hidden") {
          return { visible: false };
        }
        if (selector === "#readonly") {
          return { editable: false };
        }
        if (selector === "#missing") {
          return { found: false, visible: false, editable: false, rect: null };
        }
        return null;
      },
    });
    const log: string[] = [];
    const page = makeTestPlaywrightPage(log, cdp);
    humanizePage(page, { seed: 21, sleep: false });
    await assert.rejects(() => page.click("#hidden"), /not visible/i);
    await assert.rejects(() => page.click("#missing"), /not found/i);
    await assert.rejects(
      () => page.locator("#readonly").fill("x"),
      /not editable/i,
    );
    await assert.rejects(
      () => page.locator("#readonly").type("x"),
      /not editable/i,
    );
    assert.ok(
      !log.some(
        (e) =>
          e.startsWith("origClick:") ||
          e.startsWith("origLocFill:") ||
          e.startsWith("origLocType:"),
      ),
    );

    // Partial occlusion: first two candidate points fail, third succeeds.
    let hitCount = 0;
    const retryCdp = makeMockCdp({
      hitTest: () => {
        hitCount += 1;
        return hitCount >= 3;
      },
    });
    const retryLog: string[] = [];
    const retryPage = makeTestPlaywrightPage(retryLog, retryCdp);
    humanizePage(retryPage, { seed: 22, sleep: false });
    await retryPage.click("#btn");
    assert.equal(retryCdp.hitTests.length, 3);
    const candidates = retryCdp.hitTests.map((h) => `${h.x},${h.y}`);
    assert.ok(
      new Set(candidates).size >= 2,
      "occlusion retry must test distinct candidate points",
    );
    assert.equal(retryCdp.hitTests[2]!.hit, true);
    for (const ht of retryCdp.hitTests) {
      assert.ok(ht.x >= 100 && ht.x <= 320, `candidate x outside target: ${ht.x}`);
      assert.ok(ht.y >= 150 && ht.y <= 186, `candidate y outside target: ${ht.y}`);
    }
    const pressed = retryCdp.inputEvents.find(
      (e) =>
        e.method === "Input.dispatchMouseEvent" &&
        e.params.type === "mousePressed",
    );
    assert.ok(pressed);
    assert.equal(pressed!.params.x, retryCdp.hitTests[2]!.x);
    assert.equal(pressed!.params.y, retryCdp.hitTests[2]!.y);
    assert.ok(!retryLog.some((e) => e.startsWith("origClick:")));

    // Fully occluded: every candidate fails and no click is dispatched.
    const blockedCdp = makeMockCdp({ hitTest: () => false });
    const blockedLog: string[] = [];
    const blockedPage = makeTestPlaywrightPage(blockedLog, blockedCdp);
    humanizePage(blockedPage, { seed: 23, sleep: false });
    await assert.rejects(() => blockedPage.click("#btn"), /occluded/i);
    assert.ok(blockedCdp.hitTests.length >= 3);
    assert.ok(
      !blockedCdp.inputEvents.some(
        (e) =>
          e.method === "Input.dispatchMouseEvent" &&
          e.params.type === "mousePressed",
      ),
    );
    assert.ok(!blockedLog.some((e) => e.startsWith("origClick:")));
  });

  it("preserves humanization and isolated-world resolution across chained Playwright locators", async () => {
    const cdp = makeMockCdp();
    const log: string[] = [];
    const page = makeTestPlaywrightPage(log, cdp);
    humanizePage(page, { seed: 31, sleep: false });
    await page
      .locator("ul")
      .locator("li")
      .filter({ hasText: "Beta" })
      .first()
      .click();
    await page
      .locator("ul")
      .locator("li")
      .filter({ hasText: "Beta" })
      .last()
      .click();
    await page.locator("ul").locator("li").nth(1).click();

    const stepChains = cdp.queries.map((q) => q.steps);
    assert.deepEqual(stepChains[0], [
      { selector: "ul" },
      { selector: "li" },
      { hasText: "Beta" },
      { nth: 0 },
    ]);
    assert.deepEqual(stepChains[1], [
      { selector: "ul" },
      { selector: "li" },
      { hasText: "Beta" },
      { nth: -1 },
    ]);
    assert.deepEqual(stepChains[2], [
      { selector: "ul" },
      { selector: "li" },
      { nth: 1 },
    ]);
    assert.ok(log.includes("chainLocator:li"));
    assert.ok(log.includes("chainFilter:Beta"));
    assert.ok(log.includes("chainFirst"));
    assert.ok(log.includes("chainLast"));
    assert.ok(log.includes("chainNth:1"));
    assert.ok(!log.some((e) => e.startsWith("origLocClick:")));
    assert.equal(
      cdp.inputEvents.filter(
        (e) =>
          e.method === "Input.dispatchMouseEvent" &&
          e.params.type === "mousePressed",
      ).length,
      3,
    );
  });

  it("supports humanized press/check/uncheck/selectOption/dragAndDrop on Playwright pages and locators", async () => {
    let checked = false;
    let pressedCount = 0;
    const capturedSelect: Array<{
      steps: SelectorStep[];
      spec: { values?: string[]; labels?: string[]; indices?: number[] };
    }> = [];
    const cdp = makeMockCdp({
      query: (steps) => {
        if (JSON.stringify(steps).includes("#agree")) {
          return {
            editable: false,
            checked,
            isInput: false,
            rect: { x: 100, y: 150, width: 20, height: 20 },
            viewport: { width: 1280, height: 720 },
          };
        }
        return null;
      },
      selectOption: (steps, spec) => {
        capturedSelect.push({ steps, spec });
        return {
          values: spec.labels?.includes("Germany") ? ["de"] : ["us"],
        };
      },
      onInput: (method, params) => {
        if (
          method === "Input.dispatchMouseEvent" &&
          params.type === "mousePressed"
        ) {
          pressedCount += 1;
        }
      },
    });
    const log: string[] = [];
    const page = makeTestPlaywrightPage(log, cdp);
    humanizePage(page, { seed: 41, sleep: false });

    await page.press("#email", "Enter");
    const enterDown = cdp.inputEvents.find(
      (e) =>
        e.method === "Input.dispatchKeyEvent" &&
        e.params.type === "keyDown" &&
        e.params.key === "Enter",
    );
    assert.ok(
      enterDown &&
        enterDown.params.code === "Enter" &&
        enterDown.params.windowsVirtualKeyCode === 13,
    );

    const beforeCheck = pressedCount;
    await page.check("#agree");
    assert.equal(pressedCount, beforeCheck + 1);
    checked = true;
    await page.check("#agree");
    assert.equal(
      pressedCount,
      beforeCheck + 1,
      "check should be a no-op when already checked",
    );
    await page.locator("#agree").uncheck();
    assert.equal(pressedCount, beforeCheck + 2);
    checked = false;
    await page.locator("#agree").uncheck();
    assert.equal(
      pressedCount,
      beforeCheck + 2,
      "uncheck should be a no-op when already unchecked",
    );

    const pageSelected = await page.selectOption("#country", {
      label: "Germany",
    });
    assert.deepEqual(pageSelected, ["de"]);
    assert.equal(capturedSelect[0]!.spec.labels?.[0], "Germany");
    const locSelected = await page.locator("#country").selectOption("us");
    assert.deepEqual(locSelected, ["us"]);
    assert.equal(capturedSelect[1]!.spec.values?.[0], "us");

    const beforeDrag = cdp.inputEvents.length;
    await page.dragAndDrop("#src", "#dst");
    const dragEvents = cdp.inputEvents
      .slice(beforeDrag)
      .filter((e) => e.method === "Input.dispatchMouseEvent");
    const dragPressed = dragEvents.find((e) => e.params.type === "mousePressed");
    const dragReleased = dragEvents.find(
      (e) => e.params.type === "mouseReleased",
    );
    assert.ok(dragPressed && dragReleased);
    const pressedX = Number(dragPressed.params.x);
    const releasedX = Number(dragReleased.params.x);
    assert.ok(
      pressedX >= 200 && pressedX <= 280,
      `drag source x out of box: ${pressedX}`,
    );
    assert.ok(
      releasedX >= 500 && releasedX <= 600,
      `drag target x out of box: ${releasedX}`,
    );
    const dragMoveWithButton = dragEvents.find(
      (e) => e.params.type === "mouseMoved" && e.params.buttons === 1,
    );
    assert.ok(dragMoveWithButton, "drag should move with buttons=1");
  });

  it("presses Escape after isolated-world selectOption to dismiss native dropdowns", async () => {
    const cdp = makeMockCdp({
      selectOption: (steps, spec) => {
        if (JSON.stringify(steps).includes("#country")) {
          return { values: spec.values ?? [] };
        }
        return { values: [] };
      },
    });
    const log: string[] = [];
    const page = makeTestPlaywrightPage(log, cdp);
    humanizePage(page, { seed: 43, sleep: false });

    const selected = await page.selectOption("#country", "de");
    assert.deepEqual(selected, ["de"]);
    const escapeEvents = cdp.inputEvents.filter(
      (e) =>
        e.method === "Input.dispatchKeyEvent" &&
        e.params.key === "Escape" &&
        e.params.code === "Escape" &&
        e.params.windowsVirtualKeyCode === 27,
    );
    const escapeDown = escapeEvents.find((e) => e.params.type === "keyDown");
    const escapeUp = escapeEvents.find((e) => e.params.type === "keyUp");
    assert.ok(escapeDown, "selectOption must press Escape after selection");
    assert.ok(escapeUp, "selectOption must release Escape after selection");

    const locatorSelected = await page.locator("#country").selectOption("us");
    assert.deepEqual(locatorSelected, ["us"]);
    assert.equal(
      cdp.inputEvents.filter(
        (e) =>
          e.method === "Input.dispatchKeyEvent" &&
          e.params.type === "keyDown" &&
          e.params.key === "Escape" &&
          e.params.code === "Escape" &&
          e.params.windowsVirtualKeyCode === 27,
      ).length,
      2,
    );
    assert.ok(!log.some((e) => e.startsWith("origSelect:")));
  });

  it("invalidates isolated world and platform cache only on main-frame navigation", async () => {
    const cdp = makeMockCdp({ platform: "Win32" });
    const log: string[] = [];
    const listeners = new Map<string, Array<(...args: unknown[]) => void>>();
    const mainFrame = { name: "main" };
    const subFrame = { name: "sub" };
    const basePage = makeTestPlaywrightPage(log, cdp);
    const origGoto = basePage.goto.bind(basePage);
    const page = {
      ...basePage,
      on(event: string, listener: (...args: unknown[]) => void) {
        const arr = listeners.get(event) ?? [];
        arr.push(listener);
        listeners.set(event, arr);
      },
      mainFrame() {
        return mainFrame;
      },
      async goto(url: string) {
        await page.keyboard.press("a");
        if (url === "/boom") {
          throw new Error("goto failed");
        }
        return await origGoto(url);
      },
    };
    const emit = (event: string, ...args: unknown[]) => {
      for (const fn of listeners.get(event) ?? []) {
        fn(...args);
      }
    };
    const platformEvals = () =>
      cdp.calls.filter(
        (c) =>
          c.method === "Runtime.evaluate" &&
          String(c.params?.expression ?? "").includes("cb:platform"),
      ).length;
    const createWorldCalls = () =>
      cdp.calls.filter((c) => c.method === "Page.createIsolatedWorld").length;

    humanizePage(page, { seed: 61, sleep: false });
    assert.ok((listeners.get("framenavigated") ?? []).length > 0);

    await page.keyboard.press("a");
    assert.equal(platformEvals(), 1);
    assert.equal(createWorldCalls(), 1);

    // Subframe navigation must keep both the isolated world and platform cache.
    cdp.platform = "MacIntel";
    emit("framenavigated", subFrame);
    await page.keyboard.press("a");
    assert.equal(platformEvals(), 1);
    assert.equal(createWorldCalls(), 1);

    // Main-frame navigation invalidates world and resets platform cache.
    emit("framenavigated", mainFrame);
    await page.keyboard.press("a");
    assert.equal(platformEvals(), 2);
    assert.equal(createWorldCalls(), 2);

    // page.goto resets world + platform before origGoto and in finally.
    cdp.platform = "Win32";
    await page.goto("/next");
    assert.equal(platformEvals(), 3);
    assert.equal(createWorldCalls(), 3);
    await page.keyboard.press("b");
    assert.equal(platformEvals(), 4);
    assert.equal(createWorldCalls(), 4);
    assert.ok(log.includes("goto:/next"));

    // finally also resets when goto throws.
    await assert.rejects(() => page.goto("/boom"), /goto failed/);
    await page.keyboard.press("a");
    assert.equal(platformEvals(), 6);
    assert.equal(createWorldCalls(), 6);
  });

  it("defaults humanizeBrowser newContext/newPage viewport to null unless explicitly provided", async () => {
    const log: string[] = [];
    const page = makeTestPlaywrightPage(log);
    const ctxCaptured: Array<Record<string, unknown> | undefined> = [];
    const pageCaptured: Array<Record<string, unknown> | undefined> = [];
    const ctx = {
      pages: () => [page],
      async newPage() {
        return page;
      },
      on() {},
    };
    const browser = {
      contexts: () => [ctx],
      async newContext(opts?: Record<string, unknown>) {
        ctxCaptured.push(opts);
        return ctx;
      },
      async newPage(opts?: Record<string, unknown>) {
        pageCaptured.push(opts);
        return page;
      },
    };

    humanizeBrowser(browser, { seed: 51, sleep: false });
    await browser.newContext();
    assert.deepEqual(ctxCaptured[0], { viewport: null });
    await browser.newContext({ viewport: { width: 1440, height: 900 } });
    assert.deepEqual(ctxCaptured[1], {
      viewport: { width: 1440, height: 900 },
    });
    await browser.newPage();
    assert.deepEqual(pageCaptured[0], { viewport: null });
    await browser.newPage({ viewport: null, userAgent: "UA" });
    assert.deepEqual(pageCaptured[1], { viewport: null, userAgent: "UA" });
  });

  it("humanizes Puppeteer with CDP input dispatch, actionability, occlusion, and fallback", async () => {
    const pptrCdp = makeMockCdp();
    const pptrLog: string[] = [];
    const pptrPage = makeTestPuppeteerPage(pptrLog, pptrCdp);
    const pptrBrowser = {
      async pages() {
        return [pptrPage];
      },
      async newPage() {
        return pptrPage;
      },
      on() {},
    };

    await humanizePuppeteerBrowser(pptrBrowser, { seed: 99, sleep: false });
    await pptrPage.type("#search", "ok!");

    assert.ok(
      pptrCdp.calls.some((c) => c.method === "Page.createIsolatedWorld"),
      "Puppeteer humanizer must create an isolated world",
    );
    const moves = pptrCdp.inputEvents.filter(
      (e) =>
        e.method === "Input.dispatchMouseEvent" && e.params.type === "mouseMoved",
    );
    assert.ok(moves.length >= 10);
    const first = moves[0]!.params;
    assert.ok(Number(first.x) >= 400 && Number(first.x) <= 700);
    assert.ok(Number(first.y) >= 45 && Number(first.y) <= 60);
    assert.ok(!(Number(first.x) === 0 && Number(first.y) === 0));
    const keyDowns = pptrCdp.inputEvents.filter(
      (e) =>
        e.method === "Input.dispatchKeyEvent" && e.params.type === "keyDown",
    );
    const keys = keyDowns.map((e) => e.params.key);
    assert.ok(keys.includes("o"));
    assert.ok(keys.includes("k"));
    assert.ok(keys.includes("!"));
    const bang = keyDowns.find((e) => e.params.key === "!");
    assert.ok(
      bang &&
        bang.params.windowsVirtualKeyCode === 49 &&
        bang.params.modifiers === 8,
    );
    assert.ok(
      !pptrLog.some((e) => e.startsWith("move:") || e.startsWith("kd:")),
      "Puppeteer CDP input dispatch should not call raw keyboard/mouse",
    );

    // Fallback without CDP.
    const fallbackLog: string[] = [];
    const fallbackPage = makeTestPuppeteerPage(fallbackLog);
    humanizePuppeteerPage(fallbackPage, { seed: 5, sleep: false });
    await fallbackPage.type("#search", "ok!");
    const firstRawMove = fallbackLog.find((e) => e.startsWith("move:"));
    assert.ok(firstRawMove, "expected raw mouse fallback moves");
    const [fx, fy] = firstRawMove!.slice(5).split(",").map(Number);
    assert.ok(fx! >= 400 && fx! <= 700 && fy! >= 45 && fy! <= 60);
    assert.ok(fallbackLog.includes("kd:o"));
    assert.ok(fallbackLog.includes("kd:k"));
    assert.ok(fallbackLog.includes("kd:!"));

    // Actionability + occlusion on Puppeteer.
    const actCdp = makeMockCdp({
      query: (steps) => {
        const sel = steps[0]?.selector ?? "";
        if (sel === "#hidden") {
          return { visible: false };
        }
        if (sel === "#readonly") {
          return { editable: false };
        }
        return null;
      },
    });
    const actLog: string[] = [];
    const actPage = makeTestPuppeteerPage(actLog, actCdp);
    humanizePuppeteerPage(actPage, { seed: 6, sleep: false });
    await assert.rejects(() => actPage.click("#hidden"), /not visible/i);
    await assert.rejects(
      () => actPage.type("#readonly", "x"),
      /not editable/i,
    );
    const occCdp = makeMockCdp({ hitTest: () => false });
    const occLog: string[] = [];
    const occPage = makeTestPuppeteerPage(occLog, occCdp);
    humanizePuppeteerPage(occPage, { seed: 7, sleep: false });
    await assert.rejects(() => occPage.click("#btn"), /occluded/i);
    assert.ok(!occLog.some((e) => e.startsWith("origClick:")));
  });
});

// ---------------------------------------------------------------------------
// 8. Playwright buildLaunchOptions & Puppeteer buildPuppeteerOptions
// ---------------------------------------------------------------------------

describe("Playwright and Puppeteer launch options (zero license/telemetry)", () => {
  it("resolves binaryPath or CLOAKBROWSER_BINARY_PATH without downloads", () => {
    const dir = makeTempDir();
    try {
      const bin = makeFakeBinary(dir);
      assert.equal(resolveBinaryPath(bin), path.resolve(bin));
      assert.equal(
        resolveBinaryPath(undefined, { env: { [ENV_BINARY_PATH]: bin } }),
        path.resolve(bin),
      );
      assert.throws(
        () => resolveBinaryPath(undefined, { env: {} }),
        /CLOAKBROWSER_BINARY_PATH/,
      );
      assert.throws(
        () => resolveBinaryPath(path.join(dir, "missing-chrome")),
        /not found/,
      );
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });

  it("builds hardened Playwright options with zero license or telemetry env/args", async () => {
    const dir = makeTempDir();
    try {
      const bin = makeFakeBinary(dir);
      const profile = path.join(dir, "profile");
      const winFonts = path.join(dir, "winfonts");
      fs.mkdirSync(winFonts);
      fs.writeFileSync(path.join(winFonts, "segoeui.ttf"), "ttf");

      const opts = buildLaunchOptions({
        binaryPath: bin,
        userDataDir: profile,
        platform: "windows",
        headless: true,
        proxy: "socks5://u:p@ss@127.0.0.1:1080",
        proxyBypass: "localhost",
        timezone: "America/New_York",
        locale: "en-US",
        screenWidth: 1920,
        screenHeight: 1080,
        webrtcIp: "203.0.113.10",
        windowsFontsDir: winFonts,
        runFcCache: false,
      });

      assert.equal(opts.executablePath, path.resolve(bin));
      assert.equal(opts.headless, true);
      assert.deepEqual(opts.ignoreDefaultArgs, [...IGNORE_DEFAULT_ARGS]);
      assert.equal(opts.proxy, undefined);

      // Seed was created and persisted in profile/.cloakbrowser-seed
      const persistedSeed = readSeed(profile);
      assert.ok(persistedSeed !== null);
      assert.ok(opts.args.includes(`--fingerprint=${persistedSeed}`));
      assert.ok(opts.args.includes("--fingerprint-platform=windows"));
      assert.ok(opts.args.includes("--no-sandbox"));
      assert.ok(opts.args.includes("--disable-dev-shm-usage"));
      assert.ok(opts.args.includes("--headless=new"));
      assert.ok(opts.args.includes(`--blink-settings=${DEFAULT_BLINK_SETTINGS}`));
      assert.ok(opts.args.includes("--fingerprint-timezone=America/New_York"));
      assert.ok(opts.args.includes("--lang=en-US"));
      assert.ok(opts.args.includes("--fingerprint-locale=en-US"));
      assert.ok(opts.args.includes("--fingerprint-screen-width=1920"));
      assert.ok(opts.args.includes("--fingerprint-screen-height=1080"));
      assert.ok(opts.args.includes("--fingerprint-webrtc-ip=203.0.113.10"));
      assert.ok(opts.args.includes("--proxy-server=socks5://u:p%40ss@127.0.0.1:1080"));
      assert.ok(opts.args.includes("--proxy-bypass-list=localhost"));

      for (const hardened of HARDENED_CHROME_ARGS) {
        assert.ok(opts.args.includes(hardened), `missing hardened flag ${hardened}`);
      }

      // Fontconfig isolation enabled
      assert.ok(opts.env?.FONTCONFIG_FILE);

      // Zero license, denial, update, or telemetry env/args
      const allEnvKeys = Object.keys(opts.env ?? {});
      for (const key of allEnvKeys) {
        assert.ok(!/LICENSE|DENIAL|TELEMETRY|TOKEN|CLOAK_KEY/i.test(key), `unexpected env key: ${key}`);
      }
      for (const arg of opts.args) {
        assert.ok(!/license|cloakbrowser\.dev|telemetry/i.test(arg), `unexpected arg: ${arg}`);
      }

      // Context options strip locale/timezoneId when routed via binary flags
      const ctxOpts = buildContextOptions({
        timezone: "America/New_York",
        locale: "en-US",
        contextOptions: {
          timezoneId: "UTC",
          locale: "fr-FR",
          colorScheme: "dark",
        },
      });
      assert.equal("timezoneId" in ctxOpts, false);
      assert.equal("locale" in ctxOpts, false);
      assert.equal(ctxOpts.viewport, null);
      assert.equal(ctxOpts.colorScheme, "dark");

      // Mock Playwright launch + launchPersistentContext
      let capturedLaunch: Record<string, unknown> | undefined;
      let capturedPersistentDir: string | undefined;
      let capturedPersistentOpts: Record<string, unknown> | undefined;
      const mockPw = {
        chromium: {
          async launch(o?: Record<string, unknown>) {
            capturedLaunch = o;
            return { contexts: () => [], newContext: async () => ({}) };
          },
          async launchPersistentContext(d: string, o?: Record<string, unknown>) {
            capturedPersistentDir = d;
            capturedPersistentOpts = o;
            return { pages: () => [], newPage: async () => ({}) };
          },
        },
      };

      await launch({ binaryPath: bin, seed: "33333", playwright: mockPw });
      assert.ok(capturedLaunch);
      assert.ok((capturedLaunch.args as string[]).includes("--fingerprint=33333"));

      await launchPersistentContext({
        binaryPath: bin,
        userDataDir: profile,
        playwright: mockPw,
      });
      assert.equal(capturedPersistentDir, path.resolve(profile));
      assert.ok(capturedPersistentOpts);
      // Persistent context must NOT duplicate --user-data-dir in args
      assert.ok(
        !(capturedPersistentOpts.args as string[]).some((a) =>
          a.startsWith("--user-data-dir="),
        ),
      );
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });

  it("builds hardened Puppeteer options and launches mock Puppeteer", async () => {
    const dir = makeTempDir();
    try {
      const bin = makeFakeBinary(dir);
      const profile = path.join(dir, "pptr-profile");

      const opts = buildPuppeteerOptions({
        binaryPath: bin,
        userDataDir: profile,
        platform: "macos",
        headless: false,
        proxy: "http://proxy.example:8080",
        proxyBypass: "127.0.0.1",
        allow3pCookies: true,
        portableCookies: true,
      });

      assert.equal(opts.executablePath, path.resolve(bin));
      assert.equal(opts.headless, false);
      assert.equal(opts.defaultViewport, null);
      assert.equal(opts.userDataDir, path.resolve(profile));
      assert.deepEqual(opts.ignoreDefaultArgs, [...IGNORE_DEFAULT_ARGS]);
      assert.ok(opts.args.includes("--fingerprint-platform=macos"));
      assert.ok(opts.args.includes("--start-maximized"));
      assert.ok(opts.args.includes("--proxy-server=http://proxy.example:8080"));
      assert.ok(opts.args.includes("--proxy-bypass-list=127.0.0.1"));
      assert.ok(opts.args.includes("--fingerprint-allow-3p-cookies"));
      assert.ok(opts.args.includes("--fingerprint-portable-cookies"));
      assert.ok(!opts.args.includes("--headless=new"));
      assert.ok(!opts.args.some((a) => a.startsWith("--user-data-dir=")));
      assert.ok(opts.env?.FONTCONFIG_FILE);

      // Zero license or telemetry env/args
      for (const key of Object.keys(opts.env ?? {})) {
        assert.ok(!/LICENSE|DENIAL|TELEMETRY/i.test(key));
      }

      // Direct buildChromeArgs check
      const rawArgs = buildChromeArgs({
        seed: "42424",
        platform: "linux",
        headless: true,
      });
      assert.ok(rawArgs.includes("--fingerprint=42424"));
      assert.ok(rawArgs.includes("--fingerprint-platform=linux"));

      let launchedOpts: Record<string, unknown> | undefined;
      await launchPuppeteer({
        binaryPath: bin,
        seed: "55555",
        puppeteer: {
          async launch(o?: Record<string, unknown>) {
            launchedOpts = o;
            return { pages: async () => [], newPage: async () => ({}) };
          },
        },
      });
      assert.ok(launchedOpts);
      assert.ok((launchedOpts.args as string[]).includes("--fingerprint=55555"));
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });

  it("strips context timezoneId/locale when GeoIP resolves flags and preserves them on MMDB miss", () => {
    const dir = makeTempDir();
    try {
      const dbPath = path.join(dir, "GeoLite2-City.mmdb");
      fs.writeFileSync(dbPath, buildSyntheticMmdbV2());

      const viaIp = buildContextOptions({
        geoipDb: dbPath,
        geoipIp: "8.8.8.8",
        contextOptions: {
          timezoneId: "UTC",
          locale: "fr-FR",
          colorScheme: "dark",
        },
      });
      assert.equal("timezoneId" in viaIp, false);
      assert.equal("locale" in viaIp, false);
      assert.equal(viaIp.colorScheme, "dark");
      assert.equal(viaIp.viewport, null);

      const viaLiteralProxy = buildContextOptions({
        geoipDb: dbPath,
        proxy: "http://8.8.8.8:8080",
        contextOptions: { timezoneId: "UTC", locale: "fr-FR" },
      });
      assert.equal("timezoneId" in viaLiteralProxy, false);
      assert.equal("locale" in viaLiteralProxy, false);

      // Explicit timezoneId alias routes through flags and strips context alias.
      const viaAlias = buildContextOptions({
        timezoneId: "Asia/Tokyo",
        contextOptions: { timezoneId: "UTC", locale: "fr-FR" },
      });
      assert.equal("timezoneId" in viaAlias, false);
      assert.equal(viaAlias.locale, "fr-FR");

      // MMDB miss: no flag values resolved, so context values are preserved.
      const miss = buildContextOptions({
        geoipDb: dbPath,
        geoipIp: "203.0.113.5",
        contextOptions: { timezoneId: "UTC", locale: "fr-FR" },
      });
      assert.equal(miss.timezoneId, "UTC");
      assert.equal(miss.locale, "fr-FR");

      // Pre-resolved geo options are used without a second lookup.
      const preResolved = buildContextOptions(
        {
          geoipDb: dbPath,
          geoipIp: "8.8.8.8",
          contextOptions: { timezoneId: "UTC", locale: "fr-FR" },
        },
        { timezone: "Europe/Berlin", locale: "de-DE" },
      );
      assert.equal("timezoneId" in preResolved, false);
      assert.equal("locale" in preResolved, false);
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });

  it("launchContext closes browser on newContext failure and on context.close()", async () => {
    const dir = makeTempDir();
    try {
      const bin = makeFakeBinary(dir);

      let failedBrowserClosed = false;
      const failPw = {
        chromium: {
          launchPersistentContext: unsupportedLaunchPersistentContext,
          async launch() {
            return {
              async newContext() {
                throw new Error("newContext boom");
              },
              async close() {
                failedBrowserClosed = true;
              },
            };
          },
        },
      };
      await assert.rejects(
        () =>
          launchContext({
            binaryPath: bin,
            seed: "11111",
            playwright: failPw,
          }),
        /newContext boom/,
      );
      assert.equal(failedBrowserClosed, true);

      let failingCloseBrowserClosed = false;
      const failClosePw = {
        chromium: {
          launchPersistentContext: unsupportedLaunchPersistentContext,
          async launch() {
            return {
              async newContext() {
                throw new Error("newContext boom 2");
              },
              async close() {
                failingCloseBrowserClosed = true;
                throw new Error("secondary close failure");
              },
            };
          },
        },
      };
      await assert.rejects(
        () =>
          launchContext({
            binaryPath: bin,
            seed: "11112",
            playwright: failClosePw,
          }),
        /newContext boom 2/,
      );
      assert.equal(failingCloseBrowserClosed, true);

      let browserClosed = false;
      let contextClosed = false;
      const okPw = {
        chromium: {
          launchPersistentContext: unsupportedLaunchPersistentContext,
          async launch() {
            return {
              async newContext() {
                return {
                  async close() {
                    contextClosed = true;
                  },
                };
              },
              async close() {
                browserClosed = true;
              },
            };
          },
        },
      };
      const ctx = (await launchContext({
        binaryPath: bin,
        seed: "11113",
        playwright: okPw,
      })) as { close?: () => Promise<void> };
      assert.equal(typeof ctx.close, "function");
      await ctx.close?.();
      assert.equal(contextClosed, true);
      assert.equal(browserClosed, true);

      let browserClosedOnError = false;
      let contextClosedOnError = false;
      const throwingClosePw = {
        chromium: {
          launchPersistentContext: unsupportedLaunchPersistentContext,
          async launch() {
            return {
              async newContext() {
                return {
                  async close() {
                    contextClosedOnError = true;
                    throw new Error("context close failed");
                  },
                };
              },
              async close() {
                browserClosedOnError = true;
              },
            };
          },
        },
      };
      const ctx2 = (await launchContext({
        binaryPath: bin,
        seed: "11114",
        playwright: throwingClosePw,
      })) as { close?: () => Promise<void> };
      await assert.rejects(() => ctx2.close!(), /context close failed/);
      assert.equal(contextClosedOnError, true);
      assert.equal(browserClosedOnError, true);
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });

  it("resolves missing timezone/locale locally from geoipDb for Playwright and Puppeteer options", () => {
    const dir = makeTempDir();
    try {
      const bin = makeFakeBinary(dir);
      const dbPath = path.join(dir, "GeoLite2-City.mmdb");
      fs.writeFileSync(dbPath, buildSyntheticMmdbV2());

      const pwOpts = buildLaunchOptions({
        binaryPath: bin,
        geoipDb: dbPath,
        geoipIp: "8.8.8.8",
      });
      assert.ok(pwOpts.args.includes("--fingerprint-timezone=Europe/Berlin"));
      assert.ok(pwOpts.args.includes("--lang=de-DE"));
      assert.ok(pwOpts.args.includes("--fingerprint-locale=de-DE"));
      assert.equal("geoipDb" in pwOpts, false);
      assert.equal("geoipIp" in pwOpts, false);

      // Infer IP from a literal-IP proxy hostname when geoipIp is omitted.
      const viaProxy = buildLaunchOptions({
        binaryPath: bin,
        proxy: "http://8.8.8.8:8080",
        geoipDb: dbPath,
      });
      assert.ok(viaProxy.args.includes("--fingerprint-timezone=Europe/Berlin"));
      assert.ok(viaProxy.args.includes("--lang=de-DE"));
      assert.equal(extractProxyIp("http://8.8.8.8:8080"), "8.8.8.8");
      assert.equal(extractProxyIp("http://proxy.example:8080"), null);

      // Explicit timezone/locale values are never overwritten.
      const partial = buildLaunchOptions({
        binaryPath: bin,
        geoipDb: dbPath,
        geoipIp: "8.8.8.8",
        timezone: "UTC",
      });
      assert.ok(partial.args.includes("--fingerprint-timezone=UTC"));
      assert.ok(partial.args.includes("--fingerprint-locale=de-DE"));
      assert.ok(!partial.args.includes("--fingerprint-timezone=Europe/Berlin"));

      assert.throws(
        () => buildLaunchOptions({ binaryPath: bin, geoipDb: dbPath }),
        /geoipIp is required/,
      );
      assert.throws(
        () => buildLaunchOptions({ binaryPath: bin, geoipIp: "8.8.8.8" }),
        /geoipDb must be provided/,
      );
      assert.throws(
        () =>
          buildLaunchOptions({
            binaryPath: bin,
            proxy: "http://proxy.example:8080",
            geoipDb: dbPath,
          }),
        /geoipIp is required/,
      );

      const pptrOpts = buildPuppeteerOptions({
        binaryPath: bin,
        geoipDb: dbPath,
        geoipIp: "8.8.8.8",
      });
      assert.ok(pptrOpts.args.includes("--fingerprint-timezone=Europe/Berlin"));
      assert.ok(pptrOpts.args.includes("--lang=de-DE"));
      assert.ok(pptrOpts.args.includes("--fingerprint-locale=de-DE"));
      assert.equal("geoipDb" in pptrOpts, false);

      const pptrProxy = buildPuppeteerOptions({
        binaryPath: bin,
        proxy: "socks5://8.8.8.8:1080",
        geoipDb: dbPath,
        locale: "en-GB",
      });
      assert.ok(pptrProxy.args.includes("--fingerprint-timezone=Europe/Berlin"));
      assert.ok(pptrProxy.args.includes("--fingerprint-locale=en-GB"));
      assert.ok(pptrProxy.args.includes("--lang=en-GB"));
    } finally {
      fs.rmSync(dir, { recursive: true, force: true });
    }
  });
});
