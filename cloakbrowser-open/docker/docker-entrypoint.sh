#!/bin/sh
# Default: headless Chrome with CDP on 0.0.0.0:9222.
# HEADLESS=0: Xvfb + openbox + x11vnc + noVNC, headed Chrome in the VNC session.
# Any explicit command is executed as-is, e.g.:
#   docker run ... image /opt/cloakbrowser/chromedriver --port=9515 --allowed-ips=0.0.0.0
set -eu

CHROME="${CHROME:-/opt/cloakbrowser/chrome}"
PROFILE="${PROFILE_DIR:-/profile}"
PLATFORM="${FINGERPRINT_PLATFORM:-windows}"
URL="${START_URL:-about:blank}"
SEED_FILE="$PROFILE/.cloakbrowser-seed"
WINDOWS_FONTS="${WINDOWS_FONTS:-/usr/share/fonts/windows}"
FONT_CONF=/tmp/cloakbrowser-fonts.conf
FONT_CACHE=/tmp/cloakbrowser-fontcache
FINGERPRINT_TIMEZONE="${FINGERPRINT_TIMEZONE:-}"
TZ="${TZ:-}"
HARDWARE_GPU="${HARDWARE_GPU:-auto}"
GPU_BACKEND="${GPU_BACKEND:-gl}"

setup_fonts() {
    case "$PLATFORM" in
        windows)
            has_fonts=0
            if [ -d "$WINDOWS_FONTS" ] && [ -n "$(find "$WINDOWS_FONTS" -maxdepth 3 \( -type f -o -type l \) \( -iname '*.ttf' -o -iname '*.otf' -o -iname '*.ttc' \) 2>/dev/null | head -n 1)" ]; then
                has_fonts=1
            fi

            if [ "$has_fonts" = "1" ]; then
                # Real Windows fonts are mounted. Replace the system fontconfig
                # file so font enumeration / matching sees ONLY the Windows font
                # directory (never Liberation/Carlito/Caladea/Noto) while
                # preserving Windows generic CSS family mappings.
                mkdir -p "$FONT_CACHE" 2>/dev/null || true
                cat > "$FONT_CONF" <<EOF
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <dir>$WINDOWS_FONTS</dir>
  <cachedir>$FONT_CACHE</cachedir>
  <alias binding="strong">
    <family>sans</family>
    <prefer>
      <family>Arial</family>
      <family>Segoe UI</family>
      <family>Tahoma</family>
    </prefer>
  </alias>
  <alias binding="strong">
    <family>sans-serif</family>
    <prefer>
      <family>Arial</family>
      <family>Segoe UI</family>
      <family>Tahoma</family>
    </prefer>
  </alias>
  <alias binding="strong">
    <family>serif</family>
    <prefer>
      <family>Times New Roman</family>
      <family>Georgia</family>
      <family>Cambria</family>
    </prefer>
  </alias>
  <alias binding="strong">
    <family>mono</family>
    <prefer>
      <family>Consolas</family>
      <family>Courier New</family>
    </prefer>
  </alias>
  <alias binding="strong">
    <family>monospace</family>
    <prefer>
      <family>Consolas</family>
      <family>Courier New</family>
    </prefer>
  </alias>
  <alias binding="strong">
    <family>cursive</family>
    <prefer>
      <family>Comic Sans MS</family>
    </prefer>
  </alias>
  <alias binding="strong">
    <family>fantasy</family>
    <prefer>
      <family>Impact</family>
    </prefer>
  </alias>
  <alias binding="strong">
    <family>system</family>
    <prefer>
      <family>Segoe UI</family>
      <family>Tahoma</family>
      <family>Arial</family>
    </prefer>
  </alias>
  <alias binding="strong">
    <family>system-ui</family>
    <prefer>
      <family>Segoe UI</family>
      <family>Tahoma</family>
      <family>Arial</family>
    </prefer>
  </alias>
  <alias binding="strong">
    <family>ui-sans-serif</family>
    <prefer>
      <family>Segoe UI</family>
      <family>Arial</family>
    </prefer>
  </alias>
  <alias binding="strong">
    <family>ui-serif</family>
    <prefer>
      <family>Georgia</family>
      <family>Times New Roman</family>
    </prefer>
  </alias>
  <alias binding="strong">
    <family>ui-monospace</family>
    <prefer>
      <family>Consolas</family>
      <family>Courier New</family>
    </prefer>
  </alias>
  <alias binding="strong">
    <family>emoji</family>
    <prefer>
      <family>Segoe UI Emoji</family>
    </prefer>
  </alias>
</fontconfig>
EOF
                export FONTCONFIG_FILE="$FONT_CONF"
                if command -v fc-cache >/dev/null 2>&1; then
                    fc-cache -f >/dev/null 2>&1 || true
                fi
            fi

            if command -v fc-list >/dev/null 2>&1; then
                fonts="$(fc-list 2>/dev/null || true)"
                missing=""
                for font in "Segoe UI" Calibri Consolas; do
                    if ! printf '%s\n' "$fonts" | grep -qi "$font"; then
                        missing="${missing}${missing:+, }$font"
                    fi
                done
                if [ -n "$missing" ]; then
                    printf '%s\n' "[cloakbrowser] missing Windows fonts ($missing); for best stealth mount licensed Windows fonts read-only at $WINDOWS_FONTS" >&2
                fi
            fi
            ;;
        macos)
            # Hide Windows Office metric clones (Carlito/Calibri, Caladea/Cambria)
            # when spoofing macOS so only cross-platform families remain visible.
            mkdir -p "$FONT_CACHE" 2>/dev/null || true
            cat > "$FONT_CONF" <<EOF
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "fonts.dtd">
<fontconfig>
  <include ignore_missing="yes">/etc/fonts/fonts.conf</include>
  <cachedir>$FONT_CACHE</cachedir>
  <selectfont>
    <rejectfont>
      <glob>/usr/share/fonts/truetype/crosextra/*</glob>
    </rejectfont>
  </selectfont>
</fontconfig>
EOF
            export FONTCONFIG_FILE="$FONT_CONF"
            ;;
    esac
}

# Align container/Blink timezone with the proxy egress region.
setup_timezone() {
    TIMEZONE_ARG=""
    if [ -n "$FINGERPRINT_TIMEZONE" ]; then
        TZ="$FINGERPRINT_TIMEZONE"
        export TZ
        TIMEZONE_ARG="--fingerprint-timezone=$FINGERPRINT_TIMEZONE"
    elif [ -n "$TZ" ] && [ "$TZ" != "UTC" ] && [ "$TZ" != "Etc/UTC" ]; then
        export TZ
        TIMEZONE_ARG="--fingerprint-timezone=$TZ"
    else
        printf '%s\n' "[cloakbrowser] timezone unset (defaulting to UTC); set TZ or FINGERPRINT_TIMEZONE to match your egress/proxy IP timezone (e.g. America/New_York)" >&2
    fi
}

# Enable hardware ANGLE WebGL through /dev/dri when a render node is available.
setup_gpu() {
    GPU_ARGS=""
    case "$GPU_BACKEND" in
        gl|vulkan) ;;
        *)
            printf '%s\n' "[cloakbrowser] invalid GPU_BACKEND '$GPU_BACKEND'; expected gl or vulkan, defaulting to gl" >&2
            GPU_BACKEND="gl"
            ;;
    esac

    gpu_active=0
    case "$HARDWARE_GPU" in
        1)
            gpu_active=1
            ;;
        auto)
            for dev in /dev/dri/renderD*; do
                if [ -r "$dev" ]; then
                    gpu_active=1
                    break
                fi
            done
            ;;
        0)
            ;;
        *)
            printf '%s\n' "[cloakbrowser] invalid HARDWARE_GPU '$HARDWARE_GPU'; expected auto, 1, or 0, disabling hardware GPU" >&2
            ;;
    esac

    if [ "$gpu_active" = "1" ]; then
        # ANGLE's GL/EGL backend needs an X display, which the headless path
        # does not have; use ANGLE Vulkan (Mesa RADV via /dev/dri) there.
        if [ "${HEADLESS:-1}" != "0" ] && [ "$GPU_BACKEND" = "gl" ]; then
            GPU_BACKEND="vulkan"
        fi
        GPU_ARGS="--use-gl=angle --use-angle=$GPU_BACKEND"
        if [ "${HEADLESS:-1}" = "0" ] && [ "$GPU_BACKEND" = "vulkan" ]; then
            # Xvfb has no DRI3, so Vulkan cannot present a window surface;
            # keep WebGL on hardware Vulkan and composite in software.
            GPU_ARGS="$GPU_ARGS --disable-gpu-compositing"
        fi
        printf '%s\n' "[cloakbrowser] hardware GPU enabled via /dev/dri (backend=$GPU_BACKEND)" >&2
    fi
}

# Random 5-digit seed (10000-99999), same format as the vendor wrapper.
generate_seed() {
    attempts=0
    while [ "$attempts" -lt 10 ]; do
        attempts=$((attempts + 1))
        n="$(od -An -N2 -tu2 /dev/urandom 2>/dev/null | tr -cd '0-9' || true)"
        if [ -n "$n" ] && [ "$n" -ge 0 ] && [ "$n" -le 65535 ]; then
            seed=$((10000 + n * 90000 / 65536))
            if [ "$seed" -ge 10000 ] && [ "$seed" -le 99999 ]; then
                printf '%s' "$seed"
                return 0
            fi
        fi
    done
    # Fallback in range if /dev/urandom or od is unavailable.
    seed=$((10000 + ($$ * 7919) % 90000))
    printf '%s' "$seed"
}

read_seed() {
    [ -f "$SEED_FILE" ] || return 1
    stored="$(cat "$SEED_FILE" 2>/dev/null | tr -d '[:space:]' || true)"
    case "$stored" in
        [1-9][0-9][0-9][0-9][0-9])
            printf '%s' "$stored"
            return 0
            ;;
        *)
            return 1
            ;;
    esac
}

write_seed() {
    seed_value="$1"
    tmp="$SEED_FILE.$$.tmp"
    printf '%s\n' "$seed_value" > "$tmp"
    if command -v sync >/dev/null 2>&1; then
        sync "$tmp" 2>/dev/null || true
    fi
    mv -f "$tmp" "$SEED_FILE"
}

setup_fonts

if [ "$#" -gt 0 ]; then
    exec "$@"
fi

setup_timezone
setup_gpu

mkdir -p "$PROFILE"

if [ -n "${FINGERPRINT:-}" ]; then
    FP="$FINGERPRINT"
else
    seed=""
    if seed="$(read_seed)"; then
        FP="$seed"
    else
        FP="$(generate_seed)"
        write_seed "$FP"
    fi
fi

set -- "$CHROME" \
    --no-sandbox \
    --disable-dev-shm-usage \
    --user-data-dir="$PROFILE" \
    --no-first-run \
    --no-default-browser-check \
    --fingerprint="$FP" \
    --fingerprint-platform="$PLATFORM" \
    --disable-spell-checking \
    --disable-background-networking \
    --disable-component-update \
    --disable-sync \
    --metrics-recording-only \
    --no-pings \
    --disable-client-side-phishing-detection \
    --disable-default-apps \
    --ignore-gpu-blocklist \
    --use-fake-device-for-media-stream \
    --blink-settings=availablePointerTypes=4,availableHoverTypes=2,primaryPointerType=4,primaryHoverType=2

if [ -n "$TIMEZONE_ARG" ]; then
    set -- "$@" "$TIMEZONE_ARG"
fi
if [ -n "$GPU_ARGS" ]; then
    # GPU_BACKEND is validated by setup_gpu, so word splitting is safe here.
    # shellcheck disable=SC2086
    set -- "$@" $GPU_ARGS
fi

# Chrome 159 binds DevTools to loopback; expose it on 9222 via socat.
# Chrome itself listens on 9223 in both modes.
socat TCP-LISTEN:9222,fork,reuseaddr TCP:127.0.0.1:9223 &

if [ "${HEADLESS:-1}" = "0" ]; then
    mkdir -p /tmp/.X11-unix 2>/dev/null || true
    rm -f /tmp/.X99-lock /tmp/.X11-unix/X99

    SCREEN_W="${XVFB_SCREEN_WIDTH:-1920}"
    SCREEN_H="${XVFB_SCREEN_HEIGHT:-1080}"

    XVFB_ARGS=""
    if [ -n "$GPU_ARGS" ] && [ "$GPU_BACKEND" = "vulkan" ]; then
        # ANGLE Vulkan does not need GLX; skipping it avoids Xvfb's software
        # GLX probe (and its harmless card-node permission warnings).
        XVFB_ARGS="-extension GLX"
    fi
    # EGL_LOG_LEVEL=fatal silences benign Mesa card-node permission warnings
    # from Xvfb's GLX probe while still reporting real EGL initialization errors.
    # shellcheck disable=SC2086
    env EGL_LOG_LEVEL=fatal Xvfb :99 -screen 0 "${SCREEN_W}x${SCREEN_H}x24" \
        -nolisten tcp $XVFB_ARGS &
    export DISPLAY=:99

    # Wait for X before starting the WM and Chrome.
    i=0
    while ! xdotool getdisplaygeometry >/dev/null 2>&1; do
        i=$((i + 1))
        [ "$i" -ge 50 ] && break
        sleep 0.2
    done

    openbox &
    x11vnc -display :99 -forever -shared -nopw -rfbport 5900 -localhost -quiet &
    websockify --web=/usr/share/novnc 6080 127.0.0.1:5900 &

    # Pin the persona's screen geometry to the real Xvfb framebuffer so a random
    # seed's persona screen can never be smaller than the maximized window.
    set -- "$@" \
        --fingerprint-screen-width="$SCREEN_W" \
        --fingerprint-screen-height="$SCREEN_H" \
        --start-maximized --remote-debugging-port=9223 "$URL"
    exec "$@"
fi

set -- "$@" --headless=new --remote-debugging-port=9223 "$URL"
exec "$@"
