/**
 * Clean-room deterministic SHA-256 persona generator.
 *
 * Reads `../../cloakbrowser_open/data/open-personas.json` when available and
 * falls back to an identical built-in open sample dataset so the JS package
 * remains self-contained when published standalone.
 */

import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import type {
  Persona,
  PersonaAudioProfile,
  PersonaBattery,
  PersonaBluetooth,
  PersonaCanvasProfile,
  PersonaClientHintBrand,
  PersonaClientHints,
  PersonaMediaDevice,
  PersonaNetwork,
  PersonaStorageQuota,
  PersonaVoice,
  PersonaWebGpu,
  PlatformName,
} from "./types.ts";

interface LocaleProfileEntry {
  languages: string[];
  timezone: string;
  locale: string;
}

interface GpuWebGpuEntry {
  vendor: string;
  architecture: string;
  max_texture_2d?: number;
}

interface GpuObjectEntry {
  model: string;
  device_id?: string;
  webgpu?: GpuWebGpuEntry;
}

type RawGpuEntry = string | [string, string] | GpuObjectEntry;

interface MediaDeviceCandidate {
  label: string;
  weight?: number;
}

interface MediaDevicesGroup {
  audioinput?: MediaDeviceCandidate[];
  audiooutput?: MediaDeviceCandidate[];
  videoinput?: MediaDeviceCandidate[];
}

interface MediaDevicesTable extends MediaDevicesGroup {
  by_group?: Record<string, MediaDevicesGroup>;
}

interface BatterySpec {
  kind?: string;
  charging: boolean;
  level_range?: number[];
  charging_time?: number | null;
  discharging_time?: number | null;
  weight?: number;
}

interface NetworkProfile {
  effective_type: string;
  downlink: number;
  rtt: number;
  save_data?: boolean;
  weight?: number;
}

interface BluetoothSpec {
  availability_rate?: number;
  adapters?: string[];
}

interface StorageQuotaSpec {
  tier?: string;
  quota_bytes: number;
  usage_ratio_range?: number[];
  weight?: number;
}

interface ClientHintsSpec {
  platform?: string;
  platform_versions?: string[];
  architecture?: string;
  bitness?: string;
  mobile?: boolean;
  model?: string;
  wow64?: boolean;
  brands?: PersonaClientHintBrand[];
  full_version_list?: PersonaClientHintBrand[];
}

interface AudioProfileSpec {
  id?: string;
  sample_rate?: number;
  base_latency?: number;
  oscillator_offset?: number;
  compressor_delta?: number;
  fft_delta?: number;
  weight?: number;
}

interface AudioTableSpec {
  backend?: string;
  sample_rate?: number;
  channel_count?: number;
  base_latency?: number;
  output_latency?: number;
  delta_amplitude?: number;
  profiles?: AudioProfileSpec[];
}

interface CanvasProfileSpec {
  id?: string;
  noise_amplitude?: number;
  pixel_delta_range?: number[];
  text_subpixel_jitter?: number;
  weight?: number;
}

interface CanvasTableSpec {
  rasterizer?: string;
  antialiasing?: string;
  noise_amplitude?: number;
  channel_mask?: number[];
  pixel_delta_range?: number[];
  text_subpixel_jitter?: number;
  profiles?: CanvasProfileSpec[];
}

interface PersonaTables {
  media_devices?: Record<string, MediaDevicesTable>;
  battery?: Record<string, BatterySpec[]>;
  network_quality?: { profiles?: NetworkProfile[] };
  bluetooth?: Record<string, BluetoothSpec>;
  storage_quota?: Record<string, StorageQuotaSpec[]>;
  client_hints?: Record<string, ClientHintsSpec>;
  audio?: Record<string, AudioTableSpec>;
  canvas?: Record<string, CanvasTableSpec>;
}

interface PlatformDatasetEntry {
  major_version?: number;
  user_agent: string;
  navigator_platform: string;
  screens: Array<number[]>;
  taskbar_heights: number[];
  dprs: number[];
  hardware_concurrency: number[];
  device_memory: number[];
  gpus: Record<string, RawGpuEntry[]>;
  gpu_vendor_weights?: Record<string, number>;
  fonts: string[];
  voices: PersonaVoice[];
  locale_profiles: LocaleProfileEntry[];
  client_hints?: ClientHintsSpec;
}

export interface OpenPersonaDataset {
  schema_version: number;
  note?: string;
  generator?: string;
  tables?: PersonaTables;
  platforms: Record<string, PlatformDatasetEntry>;
}

const BUILTIN_DATASET: OpenPersonaDataset = {
  schema_version: 1,
  note: "Original small sample dataset for the clean-room persona engine.",
  platforms: {
    windows: {
      major_version: 159,
      user_agent:
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36",
      navigator_platform: "Win32",
      screens: [
        [1920, 1080],
        [1920, 1200],
        [2560, 1440],
        [3440, 1440],
        [1600, 900],
        [1366, 768],
      ],
      taskbar_heights: [48],
      dprs: [1],
      hardware_concurrency: [4, 8, 12, 16, 20],
      device_memory: [4, 8, 16, 32],
      gpus: {
        intel: [
          ["Intel(R) UHD Graphics 630", "0x00003E9B"],
          ["Intel(R) UHD Graphics 620", "0x00005917"],
          ["Intel(R) Iris(R) Xe Graphics", "0x00009A49"],
          ["Intel(R) Arc(TM) Graphics", "0x00007D55"],
        ],
        nvidia: [
          ["NVIDIA GeForce RTX 3060", "0x00002504"],
          ["NVIDIA GeForce RTX 3080", "0x0000220A"],
          ["NVIDIA GeForce GTX 1660 SUPER", "0x000021C4"],
          ["NVIDIA GeForce RTX 4070", "0x00002786"],
        ],
      },
      gpu_vendor_weights: { intel: 0.62, nvidia: 0.38 },
      fonts: [
        "Arial", "Arial Black", "Arial Narrow", "Bahnschrift", "Calibri",
        "Calibri Light", "Cambria", "Cambria Math", "Candara", "Comic Sans MS",
        "Consolas", "Constantia", "Corbel", "Courier New", "Ebrima",
        "Franklin Gothic Medium", "Gabriola", "Gadugi", "Georgia", "Impact",
        "Ink Free", "Javanese Text", "Leelawadee UI", "Lucida Console",
        "Marlett", "Microsoft Sans Serif", "Mongolian Baiti", "MS Gothic",
        "MS UI Gothic", "MV Boli", "Myanmar Text", "Nirmala UI",
        "Palatino Linotype", "Segoe UI", "Segoe UI Emoji", "Segoe UI Historic",
        "Segoe UI Symbol", "Sitka", "Sylfaen", "Symbol", "Tahoma",
        "Times New Roman", "Trebuchet MS", "Verdana", "Webdings", "Wingdings",
      ],
      voices: [
        { name: "Microsoft David - English (United States)", lang: "en-US", local: true },
        { name: "Microsoft Mark - English (United States)", lang: "en-US", local: true },
        { name: "Microsoft Zira - English (United States)", lang: "en-US", local: true },
        { name: "Microsoft Hazel - English (United Kingdom)", lang: "en-GB", local: true },
        { name: "Microsoft Julie - French (France)", lang: "fr-FR", local: true },
        { name: "Microsoft Stefan - German (Germany)", lang: "de-DE", local: true },
        { name: "Microsoft Haruka - Japanese (Japan)", lang: "ja-JP", local: true },
      ],
      locale_profiles: [
        { languages: ["en-US", "en"], timezone: "America/Los_Angeles", locale: "en-US" },
        { languages: ["en-US", "en"], timezone: "America/New_York", locale: "en-US" },
        { languages: ["en-GB", "en"], timezone: "Europe/London", locale: "en-GB" },
        { languages: ["de-DE", "de", "en"], timezone: "Europe/Berlin", locale: "de-DE" },
      ],
    },
    macos: {
      major_version: 159,
      user_agent:
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36",
      navigator_platform: "MacIntel",
      screens: [
        [1440, 900, 2],
        [1512, 982, 2],
        [1728, 1117, 2],
        [2560, 1440, 1],
        [2560, 1600, 2],
      ],
      taskbar_heights: [30],
      dprs: [2],
      hardware_concurrency: [8, 10, 12, 18],
      device_memory: [8, 16, 32],
      gpus: {
        apple: ["M1 Pro", "M1 Max", "M2", "M2 Pro", "M3", "M3 Pro", "M4", "M5"],
      },
      gpu_vendor_weights: { apple: 1.0 },
      fonts: [
        "American Typewriter", "Andale Mono", "Apple Chancery", "Apple Color Emoji",
        "Apple SD Gothic Neo", "Arial", "Arial Black", "Arial Hebrew", "Arial Narrow",
        "Avenir", "Avenir Next", "Brush Script MT", "Chalkboard", "Comic Sans MS",
        "Copperplate", "Courier", "Courier New", "Didot", "Futura", "Geneva",
        "Georgia", "Helvetica", "Helvetica Neue", "Herculanum", "Impact",
        "Lucida Grande", "Menlo", "Monaco", "Optima", "Palatino", "Papyrus",
        "SF Pro Display", "SF Pro Text", "SF Mono", "Tahoma", "Times",
        "Times New Roman", "Trebuchet MS", "Verdana",
      ],
      voices: [
        { name: "Samantha", lang: "en-US", local: true },
        { name: "Albert", lang: "en-US", local: true },
        { name: "Alice", lang: "it-IT", local: true },
        { name: "Alva", lang: "sv-SE", local: true },
        { name: "Amélie", lang: "fr-CA", local: true },
        { name: "Daniel", lang: "en-GB", local: true },
        { name: "Kyoko", lang: "ja-JP", local: true },
      ],
      locale_profiles: [
        { languages: ["en-US", "en"], timezone: "America/Los_Angeles", locale: "en-US" },
        { languages: ["en-US", "en"], timezone: "America/New_York", locale: "en-US" },
        { languages: ["en-GB", "en"], timezone: "Europe/London", locale: "en-GB" },
        { languages: ["de-DE", "de", "en"], timezone: "Europe/Berlin", locale: "de-DE" },
      ],
    },
    linux: {
      major_version: 159,
      user_agent:
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36",
      navigator_platform: "Linux x86_64",
      screens: [
        [1920, 1080],
        [2560, 1440],
        [3840, 2160],
        [1600, 900],
      ],
      taskbar_heights: [0],
      dprs: [1],
      hardware_concurrency: [4, 8, 12, 16],
      device_memory: [4, 8, 16],
      gpus: {
        intel: [
          ["Intel(R) UHD Graphics 630", "0x00003E9B"],
          ["Intel(R) Iris(R) Xe Graphics", "0x00009A49"],
        ],
        nvidia: [
          ["NVIDIA GeForce RTX 3060", "0x00002504"],
          ["NVIDIA GeForce GTX 1660 SUPER", "0x000021C4"],
        ],
      },
      gpu_vendor_weights: { intel: 0.5, nvidia: 0.5 },
      fonts: [
        "DejaVu Sans", "DejaVu Sans Mono", "DejaVu Serif", "Liberation Sans",
        "Liberation Mono", "Liberation Serif", "Noto Color Emoji", "Noto Sans",
        "Noto Sans Mono", "Ubuntu", "Ubuntu Mono",
      ],
      voices: [
        { name: "English (America)", lang: "en-US", local: true },
        { name: "English (Britain)", lang: "en-GB", local: true },
      ],
      locale_profiles: [
        { languages: ["en-US", "en"], timezone: "America/Los_Angeles", locale: "en-US" },
        { languages: ["en-GB", "en"], timezone: "Europe/London", locale: "en-GB" },
      ],
    },
  },
};

/**
 * Deterministic SHA-256 counter-mode PRNG (shared algorithm with .NET library).
 */
class Sha256Rng {
  readonly seedHash: Buffer;
  counter: number;
  pool: Buffer;
  offset: number;

  constructor(tag: string) {
    this.seedHash = crypto.createHash("sha256").update(tag, "utf-8").digest();
    this.counter = 0;
    this.pool = Buffer.alloc(0);
    this.offset = 0;
  }

  private refill(): void {
    const ctr = Buffer.alloc(4);
    ctr.writeUInt32BE(this.counter >>> 0, 0);
    this.counter += 1;
    this.pool = crypto
      .createHash("sha256")
      .update(this.seedHash)
      .update(ctr)
      .digest();
    this.offset = 0;
  }

  nextUint32(): number {
    if (this.offset + 4 > this.pool.length) {
      this.refill();
    }
    const val = this.pool.readUInt32BE(this.offset);
    this.offset += 4;
    return val;
  }

  /** Uniform float64 in [0, 1) with 53-bit precision. */
  nextFloat(): number {
    const hi = this.nextUint32() >>> 5; // 27 bits
    const lo = this.nextUint32() >>> 6; // 26 bits
    return (hi * 67108864 + lo) / 9007199254740992;
  }

  /** Uniform float in [lo, hi]. */
  uniform(lo: number, hi: number): number {
    return lo + (hi - lo) * this.nextFloat();
  }

  /** Inclusive integer in [min, max]. */
  nextInt(min: number, max: number): number {
    const span = max - min + 1;
    if (span <= 1) {
      return min;
    }
    const limit = Math.floor(0x100000000 / span) * span;
    let r = this.nextUint32();
    while (r >= limit) {
      r = this.nextUint32();
    }
    return min + (r % span);
  }

  choice<T>(items: readonly T[]): T {
    if (items.length === 0) {
      throw new Error("cannot choose from an empty list");
    }
    const idx = this.nextInt(0, items.length - 1);
    return items[idx] as T;
  }

  sample<T>(items: readonly T[], k: number): T[] {
    const copy = [...items];
    const count = Math.min(k, copy.length);
    for (let i = 0; i < count; i += 1) {
      const j = this.nextInt(i, copy.length - 1);
      const tmp = copy[i] as T;
      copy[i] = copy[j] as T;
      copy[j] = tmp;
    }
    return copy.slice(0, count);
  }
}

function fieldRng(seed: string, platform: string, field: string): Sha256Rng {
  return new Sha256Rng(`cloakbrowser-open|${platform}|${seed}|${field}`);
}

function weightedChoice(
  rng: Sha256Rng,
  weights: Record<string, number>,
): string {
  const entries = Object.entries(weights);
  if (entries.length === 0) {
    throw new Error("empty weights map");
  }
  const total = entries.reduce((sum, [, w]) => sum + w, 0);
  const point = rng.nextFloat() * total;
  let acc = 0;
  for (const [key, weight] of entries) {
    acc += weight;
    if (point <= acc) {
      return key;
    }
  }
  return entries[0]![0];
}

function weightedItem<T extends { weight?: number }>(
  rng: Sha256Rng,
  items: readonly T[],
): T {
  if (items.length === 0) {
    throw new Error("cannot choose from an empty list");
  }
  let total = 0;
  for (const item of items) {
    total += Number(item.weight ?? 1.0);
  }
  if (!(total > 0)) {
    return items[items.length - 1]!;
  }
  const point = rng.nextFloat() * total;
  let acc = 0;
  for (const item of items) {
    acc += Number(item.weight ?? 1.0);
    if (point <= acc) {
      return item;
    }
  }
  return items[items.length - 1]!;
}

function stableId(seed: string, platform: string, tag: string): string {
  return crypto
    .createHash("sha256")
    .update(`cloakbrowser-open-id|${platform}|${seed}|${tag}`, "utf-8")
    .digest("hex");
}

function defaultWebGpuForVendor(vendorKey: string, model: string): PersonaWebGpu {
  let vendor = vendorKey;
  let architecture = "generic";
  let maxTexture = 16384;
  if (vendorKey === "intel") {
    vendor = "intel";
    architecture = "gen-12lp";
    maxTexture = 16384;
  } else if (vendorKey === "nvidia") {
    vendor = "nvidia";
    architecture = "ampere";
    maxTexture = 32768;
  } else if (vendorKey === "amd") {
    vendor = "amd";
    architecture = "rdna-2";
    maxTexture = 16384;
  } else if (vendorKey === "apple") {
    vendor = "apple";
    architecture = "metal-3";
    maxTexture = 16384;
  }
  return {
    vendor,
    architecture,
    maxTexture2d: maxTexture,
    device: model,
  };
}

function selectMediaDevices(
  seed: string,
  platform: string,
  gpuModel: string,
  tables: PersonaTables,
): PersonaMediaDevice[] {
  const rng = fieldRng(seed, platform, "media_devices");
  const mdTable = tables.media_devices?.[platform];
  if (!mdTable || typeof mdTable !== "object") {
    return [
      {
        kind: "audioinput",
        label: "Default Microphone",
        deviceId: "default",
        groupId: stableId(seed, platform, "grp-in").slice(0, 32),
      },
      {
        kind: "audiooutput",
        label: "Default Speakers",
        deviceId: "default",
        groupId: stableId(seed, platform, "grp-out").slice(0, 32),
      },
      {
        kind: "videoinput",
        label: "Integrated Camera",
        deviceId: stableId(seed, platform, "vid-0").slice(0, 32),
        groupId: stableId(seed, platform, "grp-vid").slice(0, 32),
      },
    ];
  }

  let source: MediaDevicesGroup = mdTable;
  if (
    platform === "macos" &&
    mdTable.by_group &&
    typeof mdTable.by_group === "object"
  ) {
    const isPro = ["Pro", "Max", "Ultra"].some((tag) =>
      gpuModel.includes(tag),
    );
    const groupName = isPro
      ? "pro"
      : rng.nextFloat() < 0.6
        ? "air"
        : "pro";
    const chosen = mdTable.by_group[groupName];
    if (chosen) {
      source = chosen;
    }
  }

  const devices: PersonaMediaDevice[] = [];
  const kinds: ReadonlyArray<"audioinput" | "audiooutput" | "videoinput"> = [
    "audioinput",
    "audiooutput",
    "videoinput",
  ];
  for (const kind of kinds) {
    const candidates = source[kind];
    if (!Array.isArray(candidates) || candidates.length === 0) {
      continue;
    }
    const chosen = weightedItem(rng, candidates);
    devices.push({
      kind,
      label: String(chosen.label ?? ""),
      deviceId: stableId(seed, platform, `dev-${kind}-0`).slice(0, 64),
      groupId: stableId(seed, platform, `grp-${kind}-0`).slice(0, 64),
    });
  }
  return devices;
}

function selectBattery(
  seed: string,
  platform: string,
  tables: PersonaTables,
): PersonaBattery {
  const rng = fieldRng(seed, platform, "battery");
  const entries = tables.battery?.[platform];
  if (!Array.isArray(entries) || entries.length === 0) {
    return {
      charging: true,
      chargingTime: 0,
      dischargingTime: null,
      level: 1.0,
    };
  }
  const spec = weightedItem(rng, entries);
  const range =
    Array.isArray(spec.level_range) && spec.level_range.length >= 2
      ? spec.level_range
      : [1.0, 1.0];
  const lo = Number(range[0] ?? 1.0);
  const hi = Number(range[1] ?? lo);
  const level = Math.round(rng.uniform(lo, hi) * 100) / 100;
  return {
    charging: Boolean(spec.charging),
    chargingTime:
      typeof spec.charging_time === "number" ? spec.charging_time : null,
    dischargingTime:
      typeof spec.discharging_time === "number" ? spec.discharging_time : null,
    level,
  };
}

function selectNetwork(
  seed: string,
  platform: string,
  tables: PersonaTables,
): PersonaNetwork {
  const rng = fieldRng(seed, platform, "network");
  const profiles = tables.network_quality?.profiles;
  if (!Array.isArray(profiles) || profiles.length === 0) {
    return { effectiveType: "4g", downlink: 10.0, rtt: 50, saveData: false };
  }
  const spec = weightedItem(rng, profiles);
  return {
    effectiveType: String(spec.effective_type ?? "4g"),
    downlink: Number(spec.downlink ?? 10.0),
    rtt: Math.trunc(Number(spec.rtt ?? 50)),
    saveData: Boolean(spec.save_data ?? false),
  };
}

function selectBluetooth(
  seed: string,
  platform: string,
  tables: PersonaTables,
): PersonaBluetooth {
  const rng = fieldRng(seed, platform, "bluetooth");
  const spec = tables.bluetooth?.[platform];
  if (!spec || typeof spec !== "object") {
    return { available: true, adapter: null };
  }
  const rate = Number(spec.availability_rate ?? 0.7);
  const available = rng.nextFloat() < rate;
  const adapters = Array.isArray(spec.adapters)
    ? spec.adapters.map((item) => String(item))
    : [];
  const adapter =
    available && adapters.length > 0 ? rng.choice(adapters) : null;
  return { available, adapter };
}

function selectStorageQuota(
  seed: string,
  platform: string,
  tables: PersonaTables,
): PersonaStorageQuota {
  const rng = fieldRng(seed, platform, "storage_quota");
  const entries = tables.storage_quota?.[platform];
  if (!Array.isArray(entries) || entries.length === 0) {
    const quota = 300 * 1024 * 1024 * 1024;
    return { quotaBytes: quota, usageBytes: Math.trunc(quota * 0.002) };
  }
  const spec = weightedItem(rng, entries);
  const quota = Math.trunc(Number(spec.quota_bytes ?? 0));
  const range =
    Array.isArray(spec.usage_ratio_range) &&
    spec.usage_ratio_range.length >= 2
      ? spec.usage_ratio_range
      : [0.001, 0.01];
  const lo = Number(range[0] ?? 0.001);
  const hi = Number(range[1] ?? 0.01);
  const usage = Math.trunc(quota * rng.uniform(lo, hi));
  return { quotaBytes: quota, usageBytes: usage };
}

function selectClientHints(
  seed: string,
  platform: string,
  p: PlatformDatasetEntry,
  tables: PersonaTables,
): PersonaClientHints {
  const rng = fieldRng(seed, platform, "client_hints");
  const spec = p.client_hints ?? tables.client_hints?.[platform];
  if (spec && typeof spec === "object") {
    const versions =
      Array.isArray(spec.platform_versions) && spec.platform_versions.length > 0
        ? spec.platform_versions.map((v) => String(v))
        : ["10.0.0"];
    const brands: PersonaClientHintBrand[] = Array.isArray(spec.brands)
      ? spec.brands.map((b) => ({
          brand: String(b.brand ?? ""),
          version: String(b.version ?? ""),
        }))
      : [];
    const fullVersionList: PersonaClientHintBrand[] = Array.isArray(
      spec.full_version_list,
    )
      ? spec.full_version_list.map((b) => ({
          brand: String(b.brand ?? ""),
          version: String(b.version ?? ""),
        }))
      : [];
    return {
      brands,
      fullVersionList,
      mobile: Boolean(spec.mobile ?? false),
      platform: String(spec.platform ?? ""),
      platformVersion: String(rng.choice(versions)),
      architecture: String(spec.architecture ?? "x86"),
      bitness: String(spec.bitness ?? "64"),
      model: String(spec.model ?? ""),
      wow64: Boolean(spec.wow64 ?? false),
    };
  }

  const major = String(p.major_version ?? 159);
  const platformName =
    platform === "windows"
      ? "Windows"
      : platform === "macos"
        ? "macOS"
        : platform === "linux"
          ? "Linux"
          : platform;
  const platformVersion =
    platform === "windows"
      ? "15.0.0"
      : platform === "macos"
        ? "15.1.0"
        : "6.8.0";
  return {
    brands: [
      { brand: "Chromium", version: major },
      { brand: "Not-A.Brand", version: "24" },
      { brand: "Google Chrome", version: major },
    ],
    fullVersionList: [
      { brand: "Chromium", version: `${major}.0.0.0` },
      { brand: "Not-A.Brand", version: "24.0.0.0" },
      { brand: "Google Chrome", version: `${major}.0.0.0` },
    ],
    mobile: false,
    platform: platformName,
    platformVersion,
    architecture: platform === "macos" ? "arm" : "x86",
    bitness: "64",
    model: "",
    wow64: false,
  };
}

function selectAudioProfile(
  seed: string,
  platform: string,
  tables: PersonaTables,
): PersonaAudioProfile {
  const rng = fieldRng(seed, platform, "audio_profile");
  const spec = tables.audio?.[platform];
  if (!spec || typeof spec !== "object") {
    return {
      backend: "default",
      profileId: `${platform}-default`,
      sampleRate: 48000,
      channelCount: 2,
      baseLatency: 0.01,
      outputLatency: 0.02,
      deltaAmplitude: 1.0e-7,
      oscillatorOffset: 1.0e-7,
      compressorDelta: -7.0e-8,
      fftDelta: 2.0e-7,
    };
  }
  const profiles = Array.isArray(spec.profiles) ? spec.profiles : [];
  const picked: AudioProfileSpec =
    profiles.length > 0 ? weightedItem(rng, profiles) : {};
  return {
    backend: String(spec.backend ?? "default"),
    profileId: String(picked.id ?? `${platform}-default`),
    sampleRate: Math.trunc(Number(picked.sample_rate ?? spec.sample_rate ?? 48000)),
    channelCount: Math.trunc(Number(spec.channel_count ?? 2)),
    baseLatency: Number(picked.base_latency ?? spec.base_latency ?? 0.01),
    outputLatency: Number(spec.output_latency ?? 0.02),
    deltaAmplitude: Number(spec.delta_amplitude ?? 1.0e-7),
    oscillatorOffset: Number(picked.oscillator_offset ?? 1.0e-7),
    compressorDelta: Number(picked.compressor_delta ?? -7.0e-8),
    fftDelta: Number(picked.fft_delta ?? 2.0e-7),
  };
}

function selectCanvasProfile(
  seed: string,
  platform: string,
  tables: PersonaTables,
): PersonaCanvasProfile {
  const rng = fieldRng(seed, platform, "canvas_profile");
  const spec = tables.canvas?.[platform];
  const seedHash = stableId(seed, platform, "canvas").slice(0, 16);
  if (!spec || typeof spec !== "object") {
    return {
      rasterizer: "skia",
      antialiasing: "default",
      profileId: `${platform}-default`,
      noiseAmplitude: 1,
      channelMask: [1, 1, 1, 0],
      pixelDeltaRange: [-1, 1],
      textSubpixelJitter: 0.012,
      seedHash,
    };
  }
  const profiles = Array.isArray(spec.profiles) ? spec.profiles : [];
  const picked: CanvasProfileSpec =
    profiles.length > 0 ? weightedItem(rng, profiles) : {};
  const channelMask = Array.isArray(spec.channel_mask)
    ? spec.channel_mask.map((v) => Number(v))
    : [1, 1, 1, 0];
  const pixelRangeRaw = Array.isArray(picked.pixel_delta_range)
    ? picked.pixel_delta_range
    : Array.isArray(spec.pixel_delta_range)
      ? spec.pixel_delta_range
      : [-1, 1];
  return {
    rasterizer: String(spec.rasterizer ?? "skia"),
    antialiasing: String(spec.antialiasing ?? "default"),
    profileId: String(picked.id ?? `${platform}-default`),
    noiseAmplitude: Math.trunc(
      Number(picked.noise_amplitude ?? spec.noise_amplitude ?? 1),
    ),
    channelMask,
    pixelDeltaRange: pixelRangeRaw.map((v) => Number(v)),
    textSubpixelJitter: Number(
      picked.text_subpixel_jitter ?? spec.text_subpixel_jitter ?? 0.012,
    ),
    seedHash,
  };
}

function defaultDatasetCandidates(): string[] {
  const currentDir = path.dirname(fileURLToPath(import.meta.url));
  return [
    path.resolve(currentDir, "../../cloakbrowser_open/data/open-personas.json"),
    path.resolve(currentDir, "../../../cloakbrowser_open/data/open-personas.json"),
  ];
}

/** Load an open persona dataset (schema v1 or v2) from disk or return the built-in fallback. */
export function loadOpenDataset(datasetPath?: string): OpenPersonaDataset {
  if (datasetPath) {
    const parsed = JSON.parse(
      fs.readFileSync(datasetPath, "utf-8"),
    ) as OpenPersonaDataset;
    if (parsed.schema_version !== 1 && parsed.schema_version !== 2) {
      throw new Error(
        `unsupported open persona dataset schema: ${String(parsed.schema_version)}`,
      );
    }
    return parsed;
  }

  for (const candidate of defaultDatasetCandidates()) {
    try {
      if (fs.statSync(candidate).isFile()) {
        const parsed = JSON.parse(
          fs.readFileSync(candidate, "utf-8"),
        ) as OpenPersonaDataset;
        if (parsed.schema_version === 1 || parsed.schema_version === 2) {
          return parsed;
        }
      }
    } catch {
      // fall through to built-in fallback
    }
  }

  return BUILTIN_DATASET;
}

export interface GeneratePersonaOptions {
  datasetPath?: string;
}

/** Generate a deterministic coherent persona for `(seed, platform)`. */
export function generatePersona(
  seed: string | number,
  platform: PlatformName = "windows",
  options?: GeneratePersonaOptions,
): Persona {
  const dataset = loadOpenDataset(options?.datasetPath);
  const p = dataset.platforms[platform];
  if (!p) {
    throw new Error(`unsupported platform: ${JSON.stringify(platform)}`);
  }
  const seedStr = String(seed);

  const localeProfile = fieldRng(seedStr, platform, "locale").choice(
    p.locale_profiles,
  );
  const screenEntry = fieldRng(seedStr, platform, "screen").choice(p.screens);
  const width = Math.trunc(screenEntry[0] ?? 1920);
  const height = Math.trunc(screenEntry[1] ?? 1080);
  const dpr =
    screenEntry.length >= 3
      ? Number(screenEntry[2])
      : Number(fieldRng(seedStr, platform, "dpr").choice(p.dprs));

  const taskbarHeight = Math.trunc(
    fieldRng(seedStr, platform, "taskbar").choice(p.taskbar_heights),
  );
  const hardwareConcurrency = Math.trunc(
    fieldRng(seedStr, platform, "hc").choice(p.hardware_concurrency),
  );
  const deviceMemory = Math.trunc(
    fieldRng(seedStr, platform, "memory").choice(p.device_memory),
  );

  const gpuWeights: Record<string, number> =
    p.gpu_vendor_weights ??
    Object.fromEntries(Object.keys(p.gpus).map((k) => [k, 1.0]));
  const vendorKey = weightedChoice(
    fieldRng(seedStr, platform, "gpu-vendor"),
    gpuWeights,
  );
  const gpuPool = p.gpus[vendorKey] ?? [];
  const gpuEntry = fieldRng(seedStr, platform, "gpu-model").choice(gpuPool);

  let model: string;
  let deviceId: string | undefined;
  let webgpuMeta: {
    vendor: string;
    architecture: string;
    maxTexture2d: number;
  } | null = null;
  if (typeof gpuEntry === "string") {
    model = gpuEntry;
  } else if (Array.isArray(gpuEntry)) {
    model = gpuEntry[0];
    deviceId = gpuEntry[1];
  } else {
    model = gpuEntry.model;
    deviceId = gpuEntry.device_id;
    const wg = gpuEntry.webgpu;
    if (wg && typeof wg === "object") {
      webgpuMeta = {
        vendor: String(wg.vendor ?? vendorKey),
        architecture: String(wg.architecture ?? "generic"),
        maxTexture2d: Number(wg.max_texture_2d ?? 16384),
      };
    }
  }

  let webglVendor: string;
  let webglRenderer: string;
  if (vendorKey === "apple") {
    webglRenderer = `ANGLE (Apple, ANGLE Metal Renderer: Apple ${model}, Unspecified Version)`;
    webglVendor = "Google Inc. (Apple)";
  } else if (platform === "windows") {
    const labelMap: Record<string, string> = {
      intel: "Intel",
      nvidia: "NVIDIA",
      amd: "AMD",
    };
    const label = labelMap[vendorKey] ?? vendorKey.toUpperCase();
    const devPart = deviceId ? ` (${deviceId})` : "";
    webglRenderer = `ANGLE (${label}, ${model}${devPart} Direct3D11 vs_5_0 ps_5_0, D3D11)`;
    webglVendor = `Google Inc. (${label})`;
  } else if (vendorKey === "nvidia") {
    webglRenderer = `ANGLE (NVIDIA Corporation, ${model}/PCIe/SSE2, OpenGL ES 3.2)`;
    webglVendor = "Google Inc. (NVIDIA Corporation)";
  } else if (vendorKey === "amd") {
    webglRenderer = `ANGLE (AMD, ${model} (radeonsi, LLVM 18.1.8, DRM 3.57), OpenGL 4.6)`;
    webglVendor = "Google Inc. (AMD)";
  } else {
    webglRenderer = `ANGLE (Intel, Mesa ${model}, OpenGL 4.6)`;
    webglVendor = "Google Inc. (Intel)";
  }

  const fontsRng = fieldRng(seedStr, platform, "fonts");
  const fonts = [...p.fonts];
  const maxDrop = Math.min(3, Math.max(0, fonts.length - 5));
  const dropCount = fontsRng.nextInt(0, maxDrop);
  if (dropCount > 0) {
    const indices = Array.from({ length: fonts.length }, (_, i) => i);
    const toRemove = fontsRng.sample(indices, dropCount).sort((a, b) => b - a);
    for (const idx of toRemove) {
      fonts.splice(idx, 1);
    }
  }

  const voicesRng = fieldRng(seedStr, platform, "voices");
  let voices = p.voices.map((v) => ({ ...v }));
  if (voices.length > 3) {
    const minKeep = Math.max(2, Math.floor(voices.length / 2));
    const keep = voicesRng.nextInt(minKeep, voices.length);
    voices = voicesRng.sample(voices, keep);
  }

  const outerHeight = Math.max(300, height - taskbarHeight);
  const innerHeight = Math.max(
    200,
    outerHeight - (platform === "windows" ? 121 : 90),
  );

  const webgpu: PersonaWebGpu = webgpuMeta
    ? {
        vendor: webgpuMeta.vendor,
        architecture: webgpuMeta.architecture,
        maxTexture2d: webgpuMeta.maxTexture2d,
        device: model,
      }
    : defaultWebGpuForVendor(vendorKey, model);

  const tables: PersonaTables = dataset.tables ?? {};

  return {
    seed: seedStr,
    platform,
    userAgent: p.user_agent,
    navigatorPlatform: p.navigator_platform,
    languages: [...localeProfile.languages],
    locale: localeProfile.locale,
    timezone: localeProfile.timezone,
    screen: {
      width,
      height,
      availWidth: width,
      availHeight: height - taskbarHeight,
      taskbarHeight,
      dpr,
    },
    window: {
      outerWidth: width,
      outerHeight,
      innerWidth: width,
      innerHeight,
    },
    hardwareConcurrency,
    deviceMemory,
    gpu: {
      vendorKey,
      model,
      webglVendor,
      webglRenderer,
    },
    webgpu,
    fonts,
    voices,
    mediaDevices: selectMediaDevices(seedStr, platform, model, tables),
    battery: selectBattery(seedStr, platform, tables),
    network: selectNetwork(seedStr, platform, tables),
    bluetooth: selectBluetooth(seedStr, platform, tables),
    storageQuota: selectStorageQuota(seedStr, platform, tables),
    clientHints: selectClientHints(seedStr, platform, p, tables),
    audioProfile: selectAudioProfile(seedStr, platform, tables),
    canvasProfile: selectCanvasProfile(seedStr, platform, tables),
  };
}

export function personaSummary(persona: Persona): string {
  return (
    `${persona.platform} seed=${persona.seed} ` +
    `screen=${persona.screen.width}x${persona.screen.height}@${persona.screen.dpr} ` +
    `hc=${persona.hardwareConcurrency} mem=${persona.deviceMemory}GB ` +
    `gpu=${persona.gpu.webglRenderer} fonts=${persona.fonts.length} voices=${persona.voices.length}`
  );
}
