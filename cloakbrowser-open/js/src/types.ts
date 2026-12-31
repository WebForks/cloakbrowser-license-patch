/**
 * Shared TypeScript types for cloakbrowser-open (Playwright + Puppeteer).
 *
 * Kept Node 22 strip-types compatible: interfaces and type aliases only
 * (no runtime enums or parameter properties).
 */

export type PlatformName = "windows" | "macos" | "linux";

export type HumanPreset = "default" | "careful";

export type RangeTuple = readonly [number, number];

export interface ProxySettings {
  /** Proxy server URL (e.g. "http://proxy:8080" or "socks5://127.0.0.1:1080"). */
  server: string;
  /** Optional proxy authentication username. */
  username?: string;
  /** Optional proxy authentication password. */
  password?: string;
  /** Comma-separated bypass rules (e.g. "localhost,127.0.0.1,.internal"). */
  bypass?: string;
}

export interface ResolvedProxy {
  /** Plain HTTP(S) proxy object suitable for Playwright's `proxy` option. */
  playwrightProxy?: ProxySettings;
  /** Extra Chrome CLI flags (`--proxy-server`, `--proxy-bypass-list`). */
  chromeArgs: string[];
  /** Normalized proxy URL (with encoded inline credentials if present). */
  normalizedServer?: string;
  /** Effective bypass list, if any. */
  bypass?: string;
}

export interface HumanConfig {
  /** Median inter-key delay in milliseconds. */
  typingDelayMs: number;
  /** Log-normal sigma controlling inter-key timing spread. */
  typingSpread: number;
  /** Key press hold duration range [min, max] in ms. */
  keyHoldMs: RangeTuple;
  /** Delay between Shift press and shifted key press [min, max] in ms. */
  shiftDownMs: RangeTuple;
  /** Offset for Shift release relative to character release [min, max] in ms. */
  shiftUpMs: RangeTuple;
  /** Probability of a thinking pause between words (scaled down mid-word). */
  typingPauseChance: number;
  /** Thinking pause duration range [min, max] in ms. */
  typingPauseMs: RangeTuple;
  /** Probability of typing a nearby QWERTY mistake followed by Backspace. */
  mistypeChance: number;

  /** Min/max number of pointer interpolation steps per stroke. */
  mouseSteps: RangeTuple;
  /** Maximum perpendicular micro-wobble amplitude in pixels. */
  mouseWobblePx: number;
  /** Probability of slight target overshoot + corrective stroke on long moves. */
  mouseOvershootChance: number;
  /** Additional overshoot distance range [min, max] in pixels. */
  mouseOvershootPx: RangeTuple;
  /** Mouse button hold duration range [min, max] in ms. */
  clickHoldMs: RangeTuple;
  /** Pre-click aim settle delay range [min, max] in ms. */
  clickAimMs: RangeTuple;

  /** Nominal wheel notch size in pixels. */
  scrollNotchPx: number;
  /** Inter-notch pause duration range [min, max] in ms. */
  scrollPauseMs: RangeTuple;
  /** Number of initial acceleration notches [min, max]. */
  scrollAccelNotches: RangeTuple;
  /** Final settle pause added after the last scroll notch [min, max] in ms. */
  scrollSettleMs: RangeTuple;
}

export interface HumanRuntimeOptions {
  /** Preset name ("default" or "careful"). */
  preset?: HumanPreset;
  /** Partial overrides on top of the selected preset. */
  config?: Partial<HumanConfig>;
  /** Optional deterministic RNG seed (defaults to non-deterministic). */
  seed?: number;
  /** Multiplier applied to delays (default 1.0; use 0 in fast tests). */
  timeScale?: number;
  /** Whether to actually await timing delays (default true). */
  sleep?: boolean;
}

export interface MousePoint {
  x: number;
  y: number;
  delayMs: number;
}

export interface ClickTiming {
  aimDelayMs: number;
  holdMs: number;
}

export interface ScrollNotch {
  deltaY: number;
  delayMs: number;
}

export interface KeyEvent {
  action: "down" | "up";
  key: string;
  code: string;
  vk: number;
  shift: boolean;
  delayMs: number;
  text: string;
}

export interface BoundingBox {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface LaunchOptions {
  /**
   * Path to a user-supplied patched Chromium binary.
   * Falls back to `CLOAKBROWSER_BINARY_PATH` environment variable.
   */
  binaryPath?: string;
  /** Run in headless mode (`--headless=new`, default: true). */
  headless?: boolean;
  /** Proxy URL string or structured proxy settings. */
  proxy?: string | ProxySettings;
  /** Proxy bypass list when `proxy` is supplied as a string. */
  proxyBypass?: string;
  /** Additional Chromium CLI arguments. */
  args?: string[];
  /** Include hardened stealth flags and `--fingerprint*` args (default: true). */
  stealthArgs?: boolean;
  /** Target spoofed platform ("windows" | "macos" | "linux", default: "windows"). */
  platform?: PlatformName;
  /** Explicit fingerprint seed (does not overwrite `.cloakbrowser-seed`). */
  seed?: string | number;
  /** Optional persistent profile directory (persists `.cloakbrowser-seed`). */
  userDataDir?: string;
  /** Directory containing real Windows font files (.ttf/.otf/.ttc). */
  windowsFontsDir?: string;
  /** Optional cache directory for fontconfig cache and Widevine CDM lookup. */
  cacheDir?: string;
  /** Run `fc-cache -f` after generating Windows fontconfig (default: true). */
  runFcCache?: boolean;
  /** Pass `--no-sandbox` (default: true). */
  noSandbox?: boolean;
  /** Pin `--fingerprint-screen-width`. */
  screenWidth?: number;
  /** Pin `--fingerprint-screen-height`. */
  screenHeight?: number;
  /** IANA timezone passed via `--fingerprint-timezone`. */
  timezone?: string;
  /** BCP-47 locale passed via `--lang` and `--fingerprint-locale`. */
  locale?: string;
  /** Optional local MaxMind MMDB v2 file for offline timezone/locale resolution. */
  geoipDb?: string;
  /** Optional IP override for `geoipDb` lookup (defaults to a literal IP proxy host). */
  geoipIp?: string;
  /** Unpacked Chrome extension directories. */
  extensionPaths?: string[];
  /** WebRTC IP passed via `--fingerprint-webrtc-ip`. */
  webrtcIp?: string;
  /** Search engine override passed via `--fingerprint-search-engine`. */
  searchEngine?: string;
  /** Pass `--fingerprint-allow-3p-cookies`. */
  allow3pCookies?: boolean;
  /** Pass `--fingerprint-portable-cookies`. */
  portableCookies?: boolean;
  /** Optional CDP remote debugging port. */
  remoteDebuggingPort?: number;
  /** Suppress `--start-maximized` in headed mode (e.g. when viewport is set). */
  suppressMaximize?: boolean;
  /** Extra environment variables merged into the browser process environment. */
  env?: Record<string, string>;
  /** Enable human-like mouse, keyboard, and scroll patching. */
  humanize?: boolean;
  /** Human behavior preset: "default" or "careful". */
  humanPreset?: HumanPreset;
  /** Partial overrides for HumanConfig. */
  humanConfig?: Partial<HumanConfig>;
  /** Optional human runtime seed/timeScale overrides. */
  humanRuntime?: Omit<HumanRuntimeOptions, "preset" | "config">;
  /** Raw options forwarded directly to Playwright/Puppeteer launch(). */
  launchOptions?: Record<string, unknown>;
  /** Internal/dry-run option: skip filesystem existence check on binaryPath. */
  skipBinaryCheck?: boolean;
  /** Internal option set by launchPersistentContext to avoid duplicate --user-data-dir. */
  persistent?: boolean;
  /** Optional pre-loaded Playwright module (`{ chromium }`) to avoid dynamic import. */
  playwright?: PlaywrightLike;
}

export interface LaunchContextOptions extends LaunchOptions {
  /** Custom user agent string for Playwright context. */
  userAgent?: string;
  /** Viewport size (null disables Playwright viewport emulation). */
  viewport?: { width: number; height: number } | null;
  /** Alias for `timezone` (routed through `--fingerprint-timezone`, never CDP). */
  timezoneId?: string;
  /** Color scheme preference. */
  colorScheme?: "light" | "dark" | "no-preference";
  /** Extra options forwarded to Playwright `browser.newContext()`. */
  contextOptions?: Record<string, unknown>;
}

export interface LaunchPersistentContextOptions extends LaunchContextOptions {
  /** Persistent profile directory path. */
  userDataDir: string;
}

export interface PuppeteerLaunchOptions extends Omit<LaunchOptions, "playwright"> {
  /** Default viewport for Puppeteer (`null` disables viewport emulation, default: null). */
  defaultViewport?: { width: number; height: number } | null;
  /** Optional pre-loaded Puppeteer module (`{ launch }`) to avoid dynamic import. */
  puppeteer?: PuppeteerLike;
}

export interface PlaywrightLaunchOptions {
  executablePath: string;
  headless: boolean;
  args: string[];
  ignoreDefaultArgs: string[];
  proxy?: ProxySettings;
  env?: Record<string, string>;
  [key: string]: unknown;
}

export interface PuppeteerPreparedOptions {
  executablePath: string;
  headless: boolean;
  args: string[];
  ignoreDefaultArgs: string[];
  defaultViewport: { width: number; height: number } | null;
  userDataDir?: string;
  env?: Record<string, string>;
  [key: string]: unknown;
}

export interface PersonaScreen {
  width: number;
  height: number;
  availWidth: number;
  availHeight: number;
  taskbarHeight: number;
  dpr: number;
}

export interface PersonaWindow {
  outerWidth: number;
  outerHeight: number;
  innerWidth: number;
  innerHeight: number;
}

export interface PersonaGpu {
  vendorKey: string;
  model: string;
  webglVendor: string;
  webglRenderer: string;
}

export interface PersonaVoice {
  name: string;
  lang: string;
  local: boolean;
}

export interface PersonaWebGpu {
  vendor: string;
  architecture: string;
  maxTexture2d: number;
  device: string;
}

export interface PersonaMediaDevice {
  kind: string;
  label: string;
  deviceId: string;
  groupId: string;
}

export interface PersonaBattery {
  charging: boolean;
  chargingTime: number | null;
  dischargingTime: number | null;
  level: number;
}

export interface PersonaNetwork {
  effectiveType: string;
  downlink: number;
  rtt: number;
  saveData: boolean;
}

export interface PersonaBluetooth {
  available: boolean;
  adapter: string | null;
}

export interface PersonaStorageQuota {
  quotaBytes: number;
  usageBytes: number;
}

export interface PersonaClientHintBrand {
  brand: string;
  version: string;
}

export interface PersonaClientHints {
  brands: PersonaClientHintBrand[];
  fullVersionList: PersonaClientHintBrand[];
  mobile: boolean;
  platform: string;
  platformVersion: string;
  architecture: string;
  bitness: string;
  model: string;
  wow64: boolean;
}

export interface PersonaAudioProfile {
  backend: string;
  profileId: string;
  sampleRate: number;
  channelCount: number;
  baseLatency: number;
  outputLatency: number;
  deltaAmplitude: number;
  oscillatorOffset: number;
  compressorDelta: number;
  fftDelta: number;
}

export interface PersonaCanvasProfile {
  rasterizer: string;
  antialiasing: string;
  profileId: string;
  noiseAmplitude: number;
  channelMask: number[];
  pixelDeltaRange: number[];
  textSubpixelJitter: number;
  seedHash: string;
}

export interface Persona {
  seed: string;
  platform: PlatformName;
  userAgent: string;
  navigatorPlatform: string;
  languages: string[];
  locale: string;
  timezone: string;
  screen: PersonaScreen;
  window: PersonaWindow;
  hardwareConcurrency: number;
  deviceMemory: number;
  gpu: PersonaGpu;
  webgpu: PersonaWebGpu;
  fonts: string[];
  voices: PersonaVoice[];
  mediaDevices: PersonaMediaDevice[];
  battery: PersonaBattery;
  network: PersonaNetwork;
  bluetooth: PersonaBluetooth;
  storageQuota: PersonaStorageQuota;
  clientHints: PersonaClientHints;
  audioProfile: PersonaAudioProfile;
  canvasProfile: PersonaCanvasProfile;
}

export interface GeoIpResult {
  ip: string;
  timezone: string | null;
  locale: string | null;
  countryIsoCode: string | null;
}

/** Minimal structural CDP session interface shared by Playwright and Puppeteer. */
export interface CdpSessionLike {
  send(method: string, params?: Record<string, unknown>): Promise<Record<string, unknown>>;
  on?(event: string, listener: (...args: unknown[]) => void): void;
  off?(event: string, listener: (...args: unknown[]) => void): void;
  detach?(): Promise<void>;
}

/** Minimal structural Playwright surface (avoids requiring playwright-core at runtime). */
export interface PlaywrightLike {
  chromium: {
    launch(options?: Record<string, unknown>): Promise<unknown>;
    launchPersistentContext(
      userDataDir: string,
      options?: Record<string, unknown>,
    ): Promise<unknown>;
  };
}

/** Minimal structural Puppeteer surface (avoids requiring puppeteer-core at runtime). */
export interface PuppeteerLike {
  launch(options?: Record<string, unknown>): Promise<unknown>;
}
