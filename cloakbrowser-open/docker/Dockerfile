FROM docker.io/library/debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive

# Chromium runtime libraries, timezone data, Mesa EGL/GLES/Vulkan (for
# optional /dev/dri hardware GPU passthrough), and Xvfb/noVNC for headed mode.
# Mesa 25 comes from bookworm-backports: bookworm's Mesa 22.3 cannot drive
# newer AMD/Intel GPUs, which would leave ANGLE on software fallback.
RUN echo "deb http://deb.debian.org/debian bookworm-backports main" \
        > /etc/apt/sources.list.d/backports.list \
    && apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl \
    libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 \
    libdbus-1-3 libdrm2 libxkbcommon0 libatspi2.0-0 libxcomposite1 \
    libxdamage1 libxfixes3 libxrandr2 libgbm1 libpango-1.0-0 \
    libcairo2 libasound2 libx11-xcb1 libfontconfig1 libx11-6 \
    libxcb1 libxext6 libxshmfence1 libglib2.0-0 libgtk-3-0 \
    libpangocairo-1.0-0 libcairo-gobject2 libgdk-pixbuf-2.0-0 \
    libxss1 libxtst6 fonts-liberation fonts-noto-color-emoji \
    fonts-crosextra-carlito fonts-crosextra-caladea \
    tzdata libegl1 libegl-mesa0 libgles2 libvulkan1 mesa-vulkan-drivers \
    xvfb x11vnc novnc websockify openbox xdotool socat \
    && apt-get install -y --no-install-recommends -t bookworm-backports \
       mesa-vulkan-drivers libgl1-mesa-dri libegl-mesa0 libgbm1 libglx-mesa0 \
    && rm -rf /var/lib/apt/lists/*

# Hide URW Base35 / X11 Type1 fonts pulled in transitively by X11/ghostscript
# dependencies, and map CSS generic families (sans-serif/serif/monospace/emoji)
# onto the installed Liberation / Noto fallback fonts (Debian's default 60-latin
# expects DejaVu, so without these rules serif/monospace collapse onto Carlito).
# Keep only true metric-compatible fonts (Liberation for Arial/Times/Courier,
# Carlito for Calibri, Caladea for Cambria, Noto Color Emoji) without faking
# aliases for unrelated Windows families like Verdana/Tahoma/Segoe UI/Consolas
# (which would create identical-width metric collisions and leak Windows font
# names into macOS personas).
# When real Windows fonts are mounted at /usr/share/fonts/windows (for
# FINGERPRINT_PLATFORM=windows), the entrypoint switches FONTCONFIG_FILE to a
# Windows-only config with proper Windows generic family mappings so Linux
# fallback families are not enumerated at all.
RUN printf '%s\n' \
    '<?xml version="1.0"?>' \
    '<!DOCTYPE fontconfig SYSTEM "fonts.dtd">' \
    '<fontconfig>' \
    '  <alias binding="strong"><family>sans-serif</family><prefer><family>Liberation Sans</family></prefer></alias>' \
    '  <alias binding="strong"><family>serif</family><prefer><family>Liberation Serif</family></prefer></alias>' \
    '  <alias binding="strong"><family>monospace</family><prefer><family>Liberation Mono</family></prefer></alias>' \
    '  <alias binding="strong"><family>system-ui</family><prefer><family>Liberation Sans</family></prefer></alias>' \
    '  <alias binding="strong"><family>emoji</family><prefer><family>Noto Color Emoji</family></prefer></alias>' \
    '  <selectfont>' \
    '    <rejectfont>' \
    '      <glob>/usr/share/fonts/opentype/urw-base35/*</glob>' \
    '      <glob>/usr/share/fonts/type1/urw-base35/*</glob>' \
    '      <glob>/usr/share/fonts/X11/Type1/*</glob>' \
    '    </rejectfont>' \
    '  </selectfont>' \
    '</fontconfig>' \
    > /etc/fonts/conf.d/99-cloakbrowser-fonts.conf

RUN useradd --create-home --uid 1000 browser \
    && mkdir -p /profile /usr/share/fonts/windows /tmp/.X11-unix \
    && chmod 1777 /tmp/.X11-unix \
    && chown browser:browser /profile /usr/share/fonts/windows

WORKDIR /opt/cloakbrowser

# The build context is cloakbrowser-linux-x64/. chrome.orig and test profiles
# are excluded by .dockerignore.
COPY --chown=browser:browser . /opt/cloakbrowser/
RUN chmod +x /opt/cloakbrowser/chrome /opt/cloakbrowser/chromedriver \
    /opt/cloakbrowser/docker-entrypoint.sh

USER browser
# FINGERPRINT is an optional override. By default the entrypoint creates a
# random per-profile seed in $PROFILE_DIR/.cloakbrowser-seed and reuses it.
ENV PATH=/opt/cloakbrowser:$PATH \
    HOME=/home/browser \
    PROFILE_DIR=/profile \
    FINGERPRINT_PLATFORM=windows \
    START_URL=about:blank

# 9222 = Chrome DevTools Protocol (headless default)
# 6080 = noVNC web UI (set HEADLESS=0)
EXPOSE 9222 6080

ENTRYPOINT ["/opt/cloakbrowser/docker-entrypoint.sh"]
