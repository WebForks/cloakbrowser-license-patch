/**
 * Offline-first pure-JS MaxMind DB (MMDB v2) reader + explicit opt-in
 * proxy exit-IP resolver.
 *
 * ZERO network calls happen by default. `resolveGeoipFromDb()` reads a local
 * `.mmdb` file entirely offline with zero external npm dependencies.
 * `resolveExitIp()` only performs a network request when explicitly invoked
 * with a caller-supplied `echoUrl`.
 */

import fs from "node:fs";
import http from "node:http";
import https from "node:https";
import net from "node:net";
import tls from "node:tls";

import { normalizeProxyUrl } from "./proxy.ts";
import type { GeoIpResult, ProxySettings } from "./types.ts";

/** Public ISO-3166-1 alpha-2 country -> BCP-47 locale table matching Python `geoip.py`. */
export const COUNTRY_LOCALE: Readonly<Record<string, string>> = Object.freeze({
  US: "en-US", GB: "en-GB", AU: "en-AU", CA: "en-CA", NZ: "en-NZ",
  IE: "en-IE", ZA: "en-ZA", SG: "en-SG", DE: "de-DE", AT: "de-AT",
  CH: "de-CH", FR: "fr-FR", BE: "fr-BE", ES: "es-ES", MX: "es-MX",
  AR: "es-AR", CO: "es-CO", CL: "es-CL", BR: "pt-BR", PT: "pt-PT",
  IT: "it-IT", NL: "nl-NL", JP: "ja-JP", KR: "ko-KR", CN: "zh-CN",
  TW: "zh-TW", HK: "zh-HK", RU: "ru-RU", UA: "uk-UA", PL: "pl-PL",
  CZ: "cs-CZ", RO: "ro-RO", IL: "he-IL", TR: "tr-TR", SA: "ar-SA",
  AE: "ar-AE", EG: "ar-EG", IN: "hi-IN", ID: "id-ID", TH: "th-TH",
  VN: "vi-VN", MY: "ms-MY", SE: "sv-SE", NO: "nb-NO", DK: "da-DK",
  FI: "fi-FI", GR: "el-GR", HU: "hu-HU", BG: "bg-BG",
});

const METADATA_MARKER = Buffer.from([
  0xab, 0xcd, 0xef,
  0x4d, 0x61, 0x78, 0x4d, 0x69, 0x6e, 0x64, 0x2e, 0x63, 0x6f, 0x6d, // "MaxMind.com"
]);
const DATA_SEPARATOR_SIZE = 16;
const MAX_METADATA_SEARCH = 128 * 1024;

export interface MmdbMetadata {
  nodeCount: number;
  recordSize: number;
  ipVersion: number;
  databaseType: string;
  binaryFormatMajorVersion: number;
  binaryFormatMinorVersion: number;
}

type MmdbValue =
  | null
  | boolean
  | number
  | bigint
  | string
  | Buffer
  | MmdbValue[]
  | { [key: string]: MmdbValue };

function parseIpv4Bytes(ip: string): Uint8Array {
  const parts = ip.split(".");
  if (parts.length !== 4) {
    throw new Error(`invalid IPv4 address: ${ip}`);
  }
  const out = new Uint8Array(4);
  for (let i = 0; i < 4; i += 1) {
    const num = Number(parts[i]);
    if (!Number.isInteger(num) || num < 0 || num > 255) {
      throw new Error(`invalid IPv4 address: ${ip}`);
    }
    out[i] = num;
  }
  return out;
}

function parseIpv6Bytes(ip: string): Uint8Array {
  let working = ip.toLowerCase();
  // Strip zone index if present
  const pct = working.indexOf("%");
  if (pct >= 0) {
    working = working.slice(0, pct);
  }
  // Handle IPv4-embedded tail like ::ffff:192.0.2.128
  const lastColon = working.lastIndexOf(":");
  if (lastColon >= 0 && working.slice(lastColon + 1).includes(".")) {
    const v4 = parseIpv4Bytes(working.slice(lastColon + 1));
    const hi = ((v4[0]! << 8) | v4[1]!).toString(16);
    const lo = ((v4[2]! << 8) | v4[3]!).toString(16);
    working = `${working.slice(0, lastColon)}:${hi}:${lo}`;
  }

  const halves = working.split("::");
  if (halves.length > 2) {
    throw new Error(`invalid IPv6 address: ${ip}`);
  }
  const left = halves[0] ? halves[0].split(":").filter(Boolean) : [];
  const right =
    halves.length === 2 && halves[1] ? halves[1].split(":").filter(Boolean) : [];
  const missing = 8 - (left.length + right.length);
  if ((halves.length === 1 && missing !== 0) || missing < 0) {
    throw new Error(`invalid IPv6 address: ${ip}`);
  }
  const groups = [
    ...left,
    ...Array.from({ length: missing }, () => "0"),
    ...right,
  ];
  const out = new Uint8Array(16);
  for (let i = 0; i < 8; i += 1) {
    const val = Number.parseInt(groups[i]!, 16);
    if (!Number.isInteger(val) || val < 0 || val > 0xffff) {
      throw new Error(`invalid IPv6 address: ${ip}`);
    }
    out[i * 2] = (val >>> 8) & 0xff;
    out[i * 2 + 1] = val & 0xff;
  }
  return out;
}

/** Minimal zero-dependency MaxMind DB v2 binary reader. */
export class MmdbReader {
  readonly buffer: Buffer;
  readonly metadata: MmdbMetadata;
  readonly nodeByteSize: number;
  readonly searchTreeSize: number;
  readonly dataSectionStart: number;
  readonly metadataOffset: number;

  constructor(buffer: Buffer) {
    this.buffer = buffer;
    const searchFrom = Math.max(0, buffer.length - MAX_METADATA_SEARCH);
    const markerIdx = buffer.lastIndexOf(METADATA_MARKER);
    if (markerIdx < searchFrom) {
      throw new Error("Invalid MMDB file: MaxMind metadata marker not found");
    }
    this.metadataOffset = markerIdx;
    const metaStart = markerIdx + METADATA_MARKER.length;
    const [rawMeta] = this.decodeAt(metaStart, metaStart, 0, buffer.length);
    if (!rawMeta || typeof rawMeta !== "object" || Array.isArray(rawMeta) || Buffer.isBuffer(rawMeta)) {
      throw new Error("Invalid MMDB file: metadata is not a map");
    }
    const m = rawMeta as Record<string, MmdbValue>;
    const nodeCount = Number(m.node_count ?? 0);
    const recordSize = Number(m.record_size ?? 0);
    const ipVersion = Number(m.ip_version ?? 4);
    if (![24, 28, 32].includes(recordSize)) {
      throw new Error(`Unsupported MMDB record_size: ${recordSize}`);
    }
    if (nodeCount <= 0) {
      throw new Error(`Invalid MMDB node_count: ${nodeCount}`);
    }

    this.metadata = {
      nodeCount,
      recordSize,
      ipVersion,
      databaseType: String(m.database_type ?? ""),
      binaryFormatMajorVersion: Number(m.binary_format_major_version ?? 2),
      binaryFormatMinorVersion: Number(m.binary_format_minor_version ?? 0),
    };
    this.nodeByteSize = (recordSize * 2) / 8;
    this.searchTreeSize = nodeCount * this.nodeByteSize;
    this.dataSectionStart = this.searchTreeSize + DATA_SEPARATOR_SIZE;
    if (this.dataSectionStart > markerIdx) {
      throw new Error(
        "Invalid MMDB file: search tree extends past metadata marker",
      );
    }
  }

  static open(filePath: string): MmdbReader {
    if (!fs.existsSync(filePath) || !fs.statSync(filePath).isFile()) {
      throw new Error(`GeoIP database not found: ${filePath}`);
    }
    return new MmdbReader(fs.readFileSync(filePath));
  }

  private ensureRange(offset: number, count: number, limit: number): void {
    if (
      !Number.isFinite(offset) ||
      !Number.isFinite(count) ||
      count < 0 ||
      offset < 0 ||
      offset > limit - count
    ) {
      throw new Error(
        `MMDB read out of bounds: offset=${offset}, count=${count}, limit=${limit}`,
      );
    }
  }

  private readNodeRecord(nodeNumber: number, bit: 0 | 1): number {
    const base = nodeNumber * this.nodeByteSize;
    if (base < 0 || base + this.nodeByteSize > this.buffer.length) {
      throw new Error(
        `MMDB search tree read out of bounds: node=${nodeNumber}`,
      );
    }
    const b = this.buffer;
    if (this.metadata.recordSize === 24) {
      const off = base + (bit === 0 ? 0 : 3);
      return ((b[off]! << 16) | (b[off + 1]! << 8) | b[off + 2]!) >>> 0;
    }
    if (this.metadata.recordSize === 28) {
      const mid = b[base + 3]!;
      if (bit === 0) {
        return (
          (((mid & 0xf0) << 20) |
            (b[base]! << 16) |
            (b[base + 1]! << 8) |
            b[base + 2]!) >>>
          0
        );
      }
      return (
        (((mid & 0x0f) << 24) |
          (b[base + 4]! << 16) |
          (b[base + 5]! << 8) |
          b[base + 6]!) >>>
        0
      );
    }
    return b.readUInt32BE(base + (bit === 0 ? 0 : 4));
  }

  private readUnsignedInt(offset: number, size: number): number {
    this.ensureRange(offset, size, this.buffer.length);
    let val = 0;
    for (let i = 0; i < size; i += 1) {
      val = val * 256 + this.buffer[offset + i]!;
    }
    return val;
  }

  private readBigUnsignedInt(offset: number, size: number): bigint {
    this.ensureRange(offset, size, this.buffer.length);
    let val = 0n;
    for (let i = 0; i < size; i += 1) {
      val = (val << 8n) | BigInt(this.buffer[offset + i]!);
    }
    return val;
  }

  private decodeSize(
    ctrlLow5: number,
    offset: number,
    limit: number,
  ): [number, number] {
    if (ctrlLow5 < 29) {
      return [ctrlLow5, offset];
    }
    if (ctrlLow5 === 29) {
      this.ensureRange(offset, 1, limit);
      return [29 + this.buffer[offset]!, offset + 1];
    }
    if (ctrlLow5 === 30) {
      this.ensureRange(offset, 2, limit);
      return [285 + this.buffer.readUInt16BE(offset), offset + 2];
    }
    this.ensureRange(offset, 3, limit);
    const b0 = this.buffer[offset]!;
    const b1 = this.buffer[offset + 1]!;
    const b2 = this.buffer[offset + 2]!;
    return [65821 + ((b0 << 16) | (b1 << 8) | b2), offset + 3];
  }

  private decodeAt(
    offset: number,
    baseOffset: number,
    depth: number,
    sectionEnd: number,
    activePointers: Set<number> = new Set<number>(),
  ): [MmdbValue, number] {
    if (depth > 64) {
      throw new Error("MMDB decode recursion limit exceeded");
    }
    if (
      !Number.isFinite(offset) ||
      offset < baseOffset ||
      offset >= sectionEnd
    ) {
      throw new Error(
        `MMDB decode offset out of bounds: ${offset} (section ${baseOffset}..${sectionEnd})`,
      );
    }
    this.ensureRange(offset, 1, sectionEnd);
    const ctrl = this.buffer[offset]!;
    let next = offset + 1;
    let type = ctrl >>> 5;

    // Type 1: pointer
    if (type === 1) {
      const pointerSize = (ctrl >>> 3) & 0x03;
      const baseVal = ctrl & 0x07;
      let ptrOffset: number;
      if (pointerSize === 0) {
        this.ensureRange(next, 1, sectionEnd);
        ptrOffset = (baseVal << 8) + this.buffer[next]!;
        next += 1;
      } else if (pointerSize === 1) {
        this.ensureRange(next, 2, sectionEnd);
        ptrOffset = (baseVal << 16) + this.buffer.readUInt16BE(next) + 2048;
        next += 2;
      } else if (pointerSize === 2) {
        this.ensureRange(next, 3, sectionEnd);
        const hi = this.buffer[next]!;
        const mid = this.buffer[next + 1]!;
        const lo = this.buffer[next + 2]!;
        ptrOffset =
          ((baseVal << 24) >>> 0) + ((hi << 16) | (mid << 8) | lo) + 526336;
        next += 3;
      } else {
        this.ensureRange(next, 4, sectionEnd);
        ptrOffset = this.buffer.readUInt32BE(next);
        next += 4;
      }
      const target = baseOffset + ptrOffset;
      if (target < baseOffset || target >= sectionEnd) {
        throw new Error(
          `MMDB pointer target out of bounds: target=${target} (section ${baseOffset}..${sectionEnd})`,
        );
      }
      if (activePointers.has(target)) {
        throw new Error(`MMDB pointer cycle detected at offset ${target}`);
      }
      const nextActive = new Set(activePointers);
      nextActive.add(target);
      const [pointed] = this.decodeAt(
        target,
        baseOffset,
        depth + 1,
        sectionEnd,
        nextActive,
      );
      return [pointed, next];
    }

    // Type 0: extended type
    if (type === 0) {
      this.ensureRange(next, 1, sectionEnd);
      type = this.buffer[next]! + 7;
      next += 1;
    }

    const [size, payloadStart] = this.decodeSize(
      ctrl & 0x1f,
      next,
      sectionEnd,
    );

    switch (type) {
      case 2: { // utf8_string
        this.ensureRange(payloadStart, size, sectionEnd);
        return [
          this.buffer.toString("utf-8", payloadStart, payloadStart + size),
          payloadStart + size,
        ];
      }
      case 3: { // double
        if (size !== 8) {
          throw new Error(`Invalid MMDB double size: ${size}`);
        }
        this.ensureRange(payloadStart, 8, sectionEnd);
        return [this.buffer.readDoubleBE(payloadStart), payloadStart + 8];
      }
      case 4: { // bytes
        this.ensureRange(payloadStart, size, sectionEnd);
        return [
          Buffer.from(this.buffer.subarray(payloadStart, payloadStart + size)),
          payloadStart + size,
        ];
      }
      case 5: // uint16
      case 6: { // uint32
        if (type === 5 && size > 2) {
          throw new Error(`Invalid MMDB uint16 size: ${size}`);
        }
        if (type === 6 && size > 4) {
          throw new Error(`Invalid MMDB uint32 size: ${size}`);
        }
        this.ensureRange(payloadStart, size, sectionEnd);
        return [this.readUnsignedInt(payloadStart, size), payloadStart + size];
      }
      case 7: { // map
        const obj: { [key: string]: MmdbValue } = {};
        let cursor = payloadStart;
        for (let i = 0; i < size; i += 1) {
          const [key, afterKey] = this.decodeAt(
            cursor,
            baseOffset,
            depth + 1,
            sectionEnd,
            activePointers,
          );
          if (typeof key !== "string") {
            throw new Error(
              `MMDB map key must be string, got ${typeof key}`,
            );
          }
          const [val, afterVal] = this.decodeAt(
            afterKey,
            baseOffset,
            depth + 1,
            sectionEnd,
            activePointers,
          );
          obj[key] = val;
          cursor = afterVal;
        }
        return [obj, cursor];
      }
      case 8: { // int32
        if (size > 4) {
          throw new Error(`Invalid MMDB int32 size: ${size}`);
        }
        this.ensureRange(payloadStart, size, sectionEnd);
        let val = 0;
        for (let i = 0; i < size; i += 1) {
          val = (val << 8) | this.buffer[payloadStart + i]!;
        }
        return [val | 0, payloadStart + size];
      }
      case 9: // uint64
      case 10: { // uint128
        if (type === 9 && size > 8) {
          throw new Error(`Invalid MMDB uint64 size: ${size}`);
        }
        if (type === 10 && size > 16) {
          throw new Error(`Invalid MMDB uint128 size: ${size}`);
        }
        this.ensureRange(payloadStart, size, sectionEnd);
        return [this.readBigUnsignedInt(payloadStart, size), payloadStart + size];
      }
      case 11: { // array
        const arr: MmdbValue[] = [];
        let cursor = payloadStart;
        for (let i = 0; i < size; i += 1) {
          const [item, afterItem] = this.decodeAt(
            cursor,
            baseOffset,
            depth + 1,
            sectionEnd,
            activePointers,
          );
          arr.push(item);
          cursor = afterItem;
        }
        return [arr, cursor];
      }
      case 14: // boolean
        return [size !== 0, payloadStart];
      case 15: { // float
        if (size !== 4) {
          throw new Error(`Invalid MMDB float size: ${size}`);
        }
        this.ensureRange(payloadStart, 4, sectionEnd);
        return [this.buffer.readFloatBE(payloadStart), payloadStart + 4];
      }
      default:
        this.ensureRange(payloadStart, size, sectionEnd);
        return [null, payloadStart + size];
    }
  }

  /** Look up an IPv4 or IPv6 address and return the decoded record or null. */
  get(ip: string): Record<string, unknown> | null {
    const family = net.isIP(ip);
    if (family === 0) {
      throw new Error(`invalid IP address: ${JSON.stringify(ip)}`);
    }
    if (family === 6 && this.metadata.ipVersion === 4) {
      throw new Error(`cannot look up IPv6 address ${ip} in an IPv4-only MMDB`);
    }

    const bytes = family === 4 ? parseIpv4Bytes(ip) : parseIpv6Bytes(ip);
    let node = 0;
    const nodeCount = this.metadata.nodeCount;

    // For IPv4 lookups in an IPv6 tree, traverse 96 leading zero bits first.
    if (family === 4 && this.metadata.ipVersion === 6) {
      for (let i = 0; i < 96 && node < nodeCount; i += 1) {
        node = this.readNodeRecord(node, 0);
      }
    }

    const bitCount = bytes.length * 8;
    for (let i = 0; i < bitCount && node < nodeCount; i += 1) {
      const byteVal = bytes[i >>> 3]!;
      const bit = ((byteVal >>> (7 - (i & 7))) & 1) as 0 | 1;
      node = this.readNodeRecord(node, bit);
    }

    if (node === nodeCount) {
      return null;
    }
    if (node > nodeCount) {
      if (node < nodeCount + DATA_SEPARATOR_SIZE) {
        throw new Error(
          `Invalid MMDB data section pointer: ${node} (points inside ${DATA_SEPARATOR_SIZE}-byte data section separator)`,
        );
      }
      const dataOffset = this.searchTreeSize + (node - nodeCount);
      if (dataOffset < this.dataSectionStart || dataOffset >= this.metadataOffset) {
        throw new Error(
          `Invalid MMDB data section pointer: ${node} (offset ${dataOffset} out of bounds)`,
        );
      }
      const [record] = this.decodeAt(
        dataOffset,
        this.dataSectionStart,
        0,
        this.metadataOffset,
      );
      if (record && typeof record === "object" && !Array.isArray(record) && !Buffer.isBuffer(record)) {
        return record as Record<string, unknown>;
      }
    }
    return null;
  }
}

/**
 * Offline GeoIP lookup against a local MaxMind GeoLite2-City/City `.mmdb` file.
 * Makes zero network calls.
 */
export function resolveGeoipFromDb(ip: string, dbPath: string): GeoIpResult {
  if (net.isIP(ip) === 0) {
    throw new Error(`invalid IP address: ${JSON.stringify(ip)}`);
  }
  const reader = MmdbReader.open(dbPath);
  const record = reader.get(ip);
  const location = (record?.location ?? undefined) as
    | Record<string, unknown>
    | undefined;
  const country = (record?.country ?? undefined) as
    | Record<string, unknown>
    | undefined;
  const regCountry = (record?.registered_country ?? undefined) as
    | Record<string, unknown>
    | undefined;

  const timezone =
    typeof location?.time_zone === "string" ? location.time_zone : null;
  const countryIsoCode =
    typeof country?.iso_code === "string"
      ? country.iso_code
      : typeof regCountry?.iso_code === "string"
        ? regCountry.iso_code
        : null;
  const locale = countryIsoCode ? (COUNTRY_LOCALE[countryIsoCode] ?? null) : null;

  return { ip, timezone, locale, countryIsoCode };
}

export interface ResolveExitIpOptions {
  /** Explicit caller-supplied IP echo endpoint (e.g. a self-hosted endpoint). */
  echoUrl: string;
  /** Optional HTTP/HTTPS/SOCKS5 proxy to tunnel the echo request through. */
  proxy?: string | ProxySettings;
  /** Request timeout in milliseconds (default: 10000). */
  timeoutMs?: number;
}

function extractIpFromBody(body: string): string {
  const trimmed = body.trim();
  if (net.isIP(trimmed) !== 0) {
    return trimmed;
  }
  try {
    const parsed = JSON.parse(trimmed) as Record<string, unknown>;
    for (const key of ["ip", "origin", "address", "query"]) {
      const val = parsed[key];
      if (typeof val === "string") {
        const candidate = val.split(",")[0]?.trim() ?? "";
        if (net.isIP(candidate) !== 0) {
          return candidate;
        }
      }
    }
  } catch {
    // not JSON
  }
  throw new Error(`Unable to parse IP address from echo response: ${trimmed.slice(0, 120)}`);
}

interface TunnelConnection {
  socket: net.Socket;
  leftover: Buffer;
}

function decodeChunkedBody(buf: Buffer): { done: boolean; body: Buffer } {
  const chunks: Buffer[] = [];
  let pos = 0;
  while (true) {
    const lineEnd = buf.indexOf("\r\n", pos);
    if (lineEnd < 0) {
      return { done: false, body: Buffer.alloc(0) };
    }
    const sizeToken = buf
      .subarray(pos, lineEnd)
      .toString("ascii")
      .split(";")[0]!
      .trim();
    const size = Number.parseInt(sizeToken, 16);
    if (!Number.isFinite(size) || size < 0) {
      return { done: false, body: Buffer.alloc(0) };
    }
    pos = lineEnd + 2;
    if (size === 0) {
      return { done: true, body: Buffer.concat(chunks) };
    }
    if (buf.length < pos + size + 2) {
      return { done: false, body: Buffer.alloc(0) };
    }
    chunks.push(buf.subarray(pos, pos + size));
    pos += size + 2;
  }
}

async function httpGetOverTunnel(
  socket: net.Socket,
  leftover: Buffer,
  hostHeader: string,
  requestPath: string,
  timeoutMs: number,
): Promise<string> {
  return await new Promise<string>((resolve, reject) => {
    let buf = leftover;
    let settled = false;
    const cleanup = () => {
      socket.off("data", onData);
      socket.off("end", onEnd);
      socket.off("close", onEnd);
      socket.off("error", onError);
      socket.off("timeout", onTimeout);
    };
    const finish = (err: Error | null, value?: string) => {
      if (settled) {
        return;
      }
      settled = true;
      cleanup();
      try {
        socket.destroy();
      } catch {
        // ignore destroy cleanup errors
      }
      if (err) {
        reject(err);
      } else {
        resolve(value ?? "");
      }
    };
    const evaluate = (ended: boolean) => {
      const headerEnd = buf.indexOf("\r\n\r\n");
      if (headerEnd < 0) {
        if (ended) {
          finish(new Error("Malformed HTTP response via proxy tunnel"));
        }
        return;
      }
      const headText = buf.subarray(0, headerEnd).toString("latin1");
      const lines = headText.split("\r\n");
      const statusLine = lines[0] ?? "";
      const match = /^HTTP\/\d(?:\.\d)?\s+(\d{3})/.exec(statusLine);
      if (!match) {
        finish(new Error(`Invalid HTTP status line: ${statusLine}`));
        return;
      }
      const status = Number(match[1]);
      if (status < 200 || status >= 300) {
        finish(
          new Error(`Proxy tunneled echo request failed with HTTP ${status}`),
        );
        return;
      }
      const headers = new Map<string, string>();
      for (const line of lines.slice(1)) {
        const colon = line.indexOf(":");
        if (colon > 0) {
          headers.set(
            line.slice(0, colon).trim().toLowerCase(),
            line.slice(colon + 1).trim(),
          );
        }
      }
      const body = buf.subarray(headerEnd + 4);
      const te = headers.get("transfer-encoding");
      if (te && te.toLowerCase().includes("chunked")) {
        const decoded = decodeChunkedBody(body);
        if (decoded.done) {
          try {
            finish(null, extractIpFromBody(decoded.body.toString("utf-8")));
          } catch (err) {
            finish(err instanceof Error ? err : new Error(String(err)));
          }
        } else if (ended) {
          finish(new Error("Malformed chunked HTTP response via proxy tunnel"));
        }
        return;
      }
      const contentLength = headers.get("content-length");
      if (contentLength !== undefined) {
        const need = Number.parseInt(contentLength, 10);
        if (!Number.isFinite(need) || need < 0) {
          finish(new Error("Invalid HTTP Content-Length via proxy tunnel"));
          return;
        }
        if (body.length >= need) {
          try {
            finish(null, extractIpFromBody(body.subarray(0, need).toString("utf-8")));
          } catch (err) {
            finish(err instanceof Error ? err : new Error(String(err)));
          }
        } else if (ended) {
          finish(new Error("Truncated HTTP response via proxy tunnel"));
        }
        return;
      }
      if (ended) {
        try {
          finish(null, extractIpFromBody(body.toString("utf-8")));
        } catch (err) {
          finish(err instanceof Error ? err : new Error(String(err)));
        }
      }
    };
    const onData = (chunk: Buffer) => {
      buf = Buffer.concat([buf, chunk]);
      evaluate(false);
    };
    const onEnd = () => evaluate(true);
    const onError = (err: Error) => finish(err);
    const onTimeout = () =>
      finish(new Error("Proxy tunneled echo request timed out"));
    socket.on("data", onData);
    socket.once("end", onEnd);
    socket.once("close", onEnd);
    socket.once("error", onError);
    socket.once("timeout", onTimeout);
    socket.setTimeout(timeoutMs);
    const path = requestPath || "/";
    const request =
      `GET ${path} HTTP/1.1\r\n` +
      `Host: ${hostHeader}\r\n` +
      "User-Agent: cloakbrowser-open\r\n" +
      "Accept: text/plain\r\n" +
      "Connection: close\r\n\r\n";
    socket.write(request);
    socket.resume();
    evaluate(false);
  });
}

async function openSocks5Tunnel(
  proxyHost: string,
  proxyPort: number,
  targetHost: string,
  targetPort: number,
  username: string | undefined,
  password: string | undefined,
  timeoutMs: number,
): Promise<TunnelConnection> {
  const userBuf = Buffer.from(username ?? "", "utf-8");
  const passBuf = Buffer.from(password ?? "", "utf-8");
  if (userBuf.length > 255 || passBuf.length > 255) {
    throw new Error("SOCKS5 credentials exceed 255-byte limit");
  }

  // Encode literal IPv4/IPv6 targets with ATYP 0x01/0x04 (never as a domain).
  const literalHost = targetHost.replace(/^\[|\]$/g, "");
  const ipFamily = net.isIP(literalHost);
  let addressPayload: Buffer;
  if (ipFamily === 4) {
    const bytes = parseIpv4Bytes(literalHost);
    addressPayload = Buffer.concat([Buffer.from([0x01]), Buffer.from(bytes)]);
  } else if (ipFamily === 6) {
    const bytes = parseIpv6Bytes(literalHost);
    addressPayload = Buffer.concat([Buffer.from([0x04]), Buffer.from(bytes)]);
  } else {
    const hostBuf = Buffer.from(targetHost, "utf-8");
    if (hostBuf.length > 255) {
      throw new Error("Target hostname exceeds SOCKS5 255-byte limit");
    }
    addressPayload = Buffer.concat([
      Buffer.from([0x03, hostBuf.length]),
      hostBuf,
    ]);
  }

  return await new Promise<TunnelConnection>((resolve, reject) => {
    const socket = net.connect({ host: proxyHost, port: proxyPort });
    socket.setTimeout(timeoutMs);

    const fail = (err: Error) => {
      socket.destroy();
      reject(err);
    };
    const onTimeout = () =>
      fail(new Error("SOCKS5 proxy handshake timed out"));
    socket.once("error", fail);
    socket.once("timeout", onTimeout);

    let recvBuf = Buffer.alloc(0);
    const waiters: Array<{
      n: number;
      resolve: (buf: Buffer) => void;
      reject: (err: Error) => void;
    }> = [];
    const pump = () => {
      while (waiters.length > 0) {
        const waiter = waiters[0]!;
        if (recvBuf.length < waiter.n) {
          break;
        }
        waiters.shift();
        const out = recvBuf.subarray(0, waiter.n);
        recvBuf = recvBuf.subarray(waiter.n);
        waiter.resolve(out);
      }
    };
    const readExactly = (n: number): Promise<Buffer> =>
      new Promise((res, rej) => {
        if (n <= 0) {
          res(Buffer.alloc(0));
          return;
        }
        waiters.push({ n, resolve: res, reject: rej });
        pump();
      });
    const onHandshakeData = (chunk: Buffer) => {
      recvBuf = Buffer.concat([recvBuf, chunk]);
      pump();
    };
    socket.on("data", onHandshakeData);
    socket.once("close", () => {
      while (waiters.length > 0) {
        const waiter = waiters.shift()!;
        waiter.reject(
          new Error("SOCKS5 proxy closed connection unexpectedly"),
        );
      }
    });

    socket.once("connect", async () => {
      try {
        const methods = username !== undefined ? [0x00, 0x02] : [0x00];
        socket.write(Buffer.from([0x05, methods.length, ...methods]));
        const greeting = await readExactly(2);
        if (greeting[0] !== 0x05) {
          throw new Error("Invalid SOCKS5 greeting response");
        }
        const selected = greeting[1]!;
        if (selected === 0xff) {
          throw new Error("SOCKS5 proxy rejected authentication methods");
        }
        if (selected === 0x02) {
          if (username === undefined) {
            throw new Error(
              "SOCKS5 proxy requires username/password authentication",
            );
          }
          socket.write(
            Buffer.concat([
              Buffer.from([0x01, userBuf.length]),
              userBuf,
              Buffer.from([passBuf.length]),
              passBuf,
            ]),
          );
          const authReply = await readExactly(2);
          if (authReply[1] !== 0x00) {
            throw new Error("SOCKS5 username/password authentication failed");
          }
        }

        const portBuf = Buffer.alloc(2);
        portBuf.writeUInt16BE(targetPort, 0);
        socket.write(
          Buffer.concat([
            Buffer.from([0x05, 0x01, 0x00]),
            addressPayload,
            portBuf,
          ]),
        );

        const head = await readExactly(4);
        if (head[0] !== 0x05) {
          throw new Error("Invalid SOCKS5 CONNECT reply version");
        }
        if (head[1] !== 0x00) {
          throw new Error(`SOCKS5 CONNECT failed with status 0x${head[1]!.toString(16)}`);
        }
        const atyp = head[3]!;
        if (atyp === 0x01) {
          await readExactly(4 + 2);
        } else if (atyp === 0x03) {
          const lenBuf = await readExactly(1);
          await readExactly(lenBuf[0]! + 2);
        } else if (atyp === 0x04) {
          await readExactly(16 + 2);
        } else {
          throw new Error(`Invalid SOCKS5 reply ATYP: 0x${atyp.toString(16)}`);
        }
        socket.off("data", onHandshakeData);
        socket.pause();
        const leftover =
          recvBuf.length > 0 ? Buffer.from(recvBuf) : Buffer.alloc(0);
        recvBuf = Buffer.alloc(0);
        socket.off("error", fail);
        socket.off("timeout", onTimeout);
        socket.setTimeout(0);
        resolve({ socket, leftover });
      } catch (err) {
        fail(err instanceof Error ? err : new Error(String(err)));
      }
    });
  });
}

async function openHttpConnectTunnel(
  proxyHost: string,
  proxyPort: number,
  targetHost: string,
  targetPort: number,
  authHeader: string | undefined,
  timeoutMs: number,
): Promise<TunnelConnection> {
  return await new Promise<TunnelConnection>((resolve, reject) => {
    const req = http.request({
      host: proxyHost,
      port: proxyPort,
      method: "CONNECT",
      path: `${targetHost}:${targetPort}`,
      headers: authHeader ? { "Proxy-Authorization": authHeader } : undefined,
      timeout: timeoutMs,
    });
    req.once("connect", (res, socket, head) => {
      if (res.statusCode !== 200) {
        socket.destroy();
        reject(new Error(`HTTP proxy CONNECT failed with status ${res.statusCode}`));
        return;
      }
      const leftover =
        head && head.length > 0 ? Buffer.from(head) : Buffer.alloc(0);
      resolve({ socket: socket as net.Socket, leftover });
    });
    req.once("error", reject);
    req.once("timeout", () => {
      req.destroy(new Error("HTTP proxy CONNECT timed out"));
    });
    req.end();
  });
}

/**
 * Explicit opt-in exit-IP resolver. Never called automatically by any launcher.
 * Requires the caller to provide `echoUrl` explicitly.
 */
export async function resolveExitIp(
  options: ResolveExitIpOptions,
): Promise<string> {
  const timeoutMs = options.timeoutMs ?? 10_000;
  const target = new URL(options.echoUrl);
  const isHttps = target.protocol === "https:";
  const targetPort = target.port
    ? Number.parseInt(target.port, 10)
    : isHttps
      ? 443
      : 80;

  if (!options.proxy) {
    const mod = isHttps ? https : http;
    return await new Promise<string>((resolve, reject) => {
      const req = mod.get(target, { timeout: timeoutMs }, (res) => {
        const chunks: Buffer[] = [];
        res.on("data", (c: Buffer) => chunks.push(c));
        res.on("end", () => {
          try {
            resolve(extractIpFromBody(Buffer.concat(chunks).toString("utf-8")));
          } catch (err) {
            reject(err);
          }
        });
      });
      req.once("error", reject);
      req.once("timeout", () => req.destroy(new Error("exit IP request timed out")));
    });
  }

  let proxyStr: string;
  if (typeof options.proxy === "string") {
    proxyStr = normalizeProxyUrl(options.proxy);
  } else {
    const base = normalizeProxyUrl(options.proxy.server);
    if (options.proxy.username) {
      const u = new URL(base);
      u.username = options.proxy.username;
      if (options.proxy.password !== undefined) {
        u.password = options.proxy.password;
      }
      proxyStr = u.toString();
    } else {
      proxyStr = base;
    }
  }

  const parsedProxy = new URL(proxyStr);
  const proxyScheme = parsedProxy.protocol.replace(":", "").toLowerCase();
  const proxyHost = parsedProxy.hostname.replace(/^\[|\]$/g, "");
  const proxyPort = parsedProxy.port
    ? Number.parseInt(parsedProxy.port, 10)
    : proxyScheme.startsWith("socks")
      ? 1080
      : 8080;
  const proxyUser = parsedProxy.username
    ? decodeURIComponent(parsedProxy.username)
    : undefined;
  const proxyPass = parsedProxy.password
    ? decodeURIComponent(parsedProxy.password)
    : undefined;
  const authHeader =
    proxyUser !== undefined
      ? `Basic ${Buffer.from(`${proxyUser}:${proxyPass ?? ""}`).toString("base64")}`
      : undefined;

  // Plain HTTP target over HTTP proxy: standard absolute-URI proxy request
  if (!isHttps && (proxyScheme === "http" || proxyScheme === "https")) {
    return await new Promise<string>((resolve, reject) => {
      const req = http.request(
        {
          host: proxyHost,
          port: proxyPort,
          method: "GET",
          path: target.toString(),
          headers: {
            Host: target.host,
            ...(authHeader ? { "Proxy-Authorization": authHeader } : {}),
          },
          timeout: timeoutMs,
        },
        (res) => {
          const chunks: Buffer[] = [];
          res.on("data", (c: Buffer) => chunks.push(c));
          res.on("end", () => {
            try {
              resolve(extractIpFromBody(Buffer.concat(chunks).toString("utf-8")));
            } catch (err) {
              reject(err);
            }
          });
        },
      );
      req.once("error", reject);
      req.once("timeout", () => req.destroy(new Error("proxy exit IP request timed out")));
      req.end();
    });
  }

  // Tunnel via SOCKS5 or HTTP CONNECT
  const tunnel: TunnelConnection =
    proxyScheme === "socks5" || proxyScheme === "socks5h"
      ? await openSocks5Tunnel(
          proxyHost,
          proxyPort,
          target.hostname,
          targetPort,
          proxyUser,
          proxyPass,
          timeoutMs,
        )
      : await openHttpConnectTunnel(
          proxyHost,
          proxyPort,
          target.hostname,
          targetPort,
          authHeader,
          timeoutMs,
        );

  if (!isHttps) {
    return await httpGetOverTunnel(
      tunnel.socket,
      tunnel.leftover,
      target.host,
      `${target.pathname}${target.search}`,
      timeoutMs,
    );
  }

  if (tunnel.leftover.length > 0) {
    tunnel.socket.unshift(tunnel.leftover);
  }
  const stream: net.Socket = tls.connect({
    socket: tunnel.socket,
    servername: target.hostname.replace(/^\[|\]$/g, ""),
  });

  return await new Promise<string>((resolve, reject) => {
    const req = https.request(
      {
        host: target.hostname.replace(/^\[|\]$/g, ""),
        port: targetPort,
        path: `${target.pathname}${target.search}`,
        method: "GET",
        createConnection: () => stream,
        timeout: timeoutMs,
      },
      (res) => {
        const chunks: Buffer[] = [];
        res.on("data", (c: Buffer) => chunks.push(c));
        res.on("end", () => {
          stream.destroy();
          try {
            resolve(extractIpFromBody(Buffer.concat(chunks).toString("utf-8")));
          } catch (err) {
            reject(err);
          }
        });
      },
    );
    req.once("error", (err) => {
      stream.destroy();
      reject(err);
    });
    req.once("timeout", () => {
      stream.destroy();
      req.destroy(new Error("tunneled exit IP request timed out"));
    });
    req.end();
  });
}
