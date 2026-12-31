/**
 * cloakbrowser-open — Clean-room, MIT-licensed Playwright & Puppeteer wrapper
 * for user-supplied patched Chromium binaries.
 *
 * Zero vendor binary downloads, zero license checks, and zero telemetry.
 */

// Playwright launch API (default)
export {
  buildContextOptions,
  buildLaunchOptions,
  humanizeBrowser,
  humanizeContext,
  humanizePage,
  launch,
  launchContext,
  launchPersistentContext,
  resolveEffectiveGeoOptions,
  type EffectiveGeoOptions,
} from "./playwright.ts";

// Puppeteer launch API
export {
  buildPuppeteerOptions,
  humanizePuppeteerBrowser,
  humanizePuppeteerPage,
  launch as launchPuppeteer,
  launchPersistentContext as launchPuppeteerPersistentContext,
} from "./puppeteer.ts";

// Hardened config & binary path resolution
export {
  DEFAULT_BLINK_SETTINGS,
  DEFAULT_WINDOWS_FONTS_DIR,
  ENV_BINARY_PATH,
  HARDENED_CHROME_ARGS,
  IGNORE_DEFAULT_ARGS,
  SEED_FILE,
  SEED_MAX,
  SEED_MIN,
  resolveBinaryPath,
  type ResolveBinaryOptions,
} from "./config.ts";

// Profile seed persistence & Chromium flags
export {
  buildChromeArgs,
  generateSeed,
  isValidSeedText,
  readSeed,
  resolveSeed,
  stealthFlags,
  writeSeed,
  type BuildChromeArgsOptions,
} from "./profiles.ts";

// Proxy normalization & routing
export {
  extractProxyIp,
  normalizeProxyUrl,
  resolveProxy,
  resolvePuppeteerProxyArgs,
} from "./proxy.ts";

// Fontconfig isolation
export {
  WINDOWS_FONT_SUFFIXES,
  hasWindowsFontFiles,
  renderMacosFontconfig,
  renderWindowsFontconfig,
  setupFontconfigEnv,
  writeFontconfig,
  type SetupFontconfigOptions,
} from "./fonts.ts";

// Linux Widevine CDM hint seeding
export {
  ENV_CDM,
  ENV_DISABLE,
  HINT_FILENAME,
  isWidevineDisabled,
  resolveCdmDir,
  seedWidevineHint,
  type WidevineOptions,
} from "./widevine.ts";

// Clean-room deterministic persona engine
export {
  generatePersona,
  loadOpenDataset,
  personaSummary,
  type GeneratePersonaOptions,
  type OpenPersonaDataset,
} from "./persona.ts";

// Offline-first GeoIP (pure-JS MMDB v2) + explicit opt-in exit-IP resolver
export {
  COUNTRY_LOCALE,
  MmdbReader,
  resolveExitIp,
  resolveGeoipFromDb,
  type MmdbMetadata,
  type ResolveExitIpOptions,
} from "./geoip.ts";

// Human-like input planners + CDP isolated world
export * from "./human/index.ts";

// Shared types
export type {
  BoundingBox,
  CdpSessionLike,
  ClickTiming,
  GeoIpResult,
  HumanConfig,
  HumanPreset,
  HumanRuntimeOptions,
  KeyEvent,
  LaunchContextOptions,
  LaunchOptions,
  LaunchPersistentContextOptions,
  MousePoint,
  Persona,
  PersonaAudioProfile,
  PersonaBattery,
  PersonaBluetooth,
  PersonaCanvasProfile,
  PersonaClientHintBrand,
  PersonaClientHints,
  PersonaGpu,
  PersonaMediaDevice,
  PersonaNetwork,
  PersonaScreen,
  PersonaStorageQuota,
  PersonaVoice,
  PersonaWebGpu,
  PersonaWindow,
  PlatformName,
  PlaywrightLaunchOptions,
  PlaywrightLike,
  ProxySettings,
  PuppeteerLaunchOptions,
  PuppeteerLike,
  PuppeteerPreparedOptions,
  RangeTuple,
  ResolvedProxy,
  ScrollNotch,
} from "./types.ts";
