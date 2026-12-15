/**
 * Phonemote — phone web app that remote-controls a Windows PC over the LAN.
 * Single-page vanilla JavaScript (no framework, no build step) served by the
 * PC and opened in the phone browser. Main areas: tab navigation
 * (Power/Remote/Mirror/Apps/Settings), token/auth handling, a relative
 * touchpad with scroll bar and air mode, the live screen Mirror (WebSocket
 * stream with an HTTP fallback), a floating text keyboard, Settings persisted
 * to localStorage, and an update banner.
 * Key globals: settings (client preferences), el (cached DOM nodes), token
 * (in-memory auth), tab, status, the mirror state object, and apiRequest()
 * (all HTTP goes through it).
 */
'use strict';

/* Phonemote — mobile web UI.
   Vanilla JavaScript, no frameworks and no build step. Fully offline: it only
   talks to the PC server over fetch to /api/*. The token travels in the
   X-Token header (never in the address bar). */

const TOKEN_KEY = 'mando_token';
const REMOTE_HELP_KEY = 'mando_joystick_help';          // kept from older versions on purpose
const AIR_SENSITIVITY_KEY = 'mando_air_sensitivity';    // air mode sensitivity
const STATUS_INTERVAL = 5000;    // ms between /api/status polls
const CONFIRM_TIMEOUT = 5000;    // ms to confirm a dangerous action

// Client-side settings: they only affect this phone and live in localStorage.
const SETTINGS_KEY = 'mando_settings';
// v4: mirrorWidth defaults to 'auto' (the old 1280 default is migrated to it).
const SETTINGS_VERSION = 4;

// Remote touchpad (relative finger movement) and cursor map.
const POINTER_LIMIT = 2000;       // contract cap for dx/dy per request
const MAX_POINTER_IN_FLIGHT = 3;  // unresolved mouse requests at most
const TRACKPAD_MAX_STEP = 200;    // maximum cursor pixels sent per animation frame
const TRACKPAD_TAP_MS = 250;      // shorter press without movement = tap
const TRACKPAD_MOVE_PX = 10;      // finger movement that turns a press into a move
const TRACKPAD_HOLD_MS = 450;     // long-press delay that starts dragging
const SCROLL_STEP_PX = 16;        // finger pixels per wheel notch
const SCROLL_NOTCH = 120;         // wheel units per notch (contract)
const SCROLL_THROTTLE_MS = 60;    // minimum time between scroll requests

// Remote scroll bar: dragging its thumb hands the scrolling over to the PC's
// wheel loop (scroll_start / scroll_stop). The Scroll speed setting scales the
// computed speed; the middle of the groove is a dead zone.
const SCROLL_DEAD_ZONE = 0.08;      // fraction of travel ignored around the centre
const SCROLL_HOLD_DELAY_MS = 140;   // press longer than this becomes a drag
const SCROLL_TAP_MOVE_PX = 6;       // finger movement that turns a press into a drag
const SCROLL_SPEED_FACTOR = { slow: 0.5, standard: 1, fast: 1.5 };

// Update awareness: the dismissed banner version is remembered so the same
// release does not nag again (a newer one does).
const UPDATE_DISMISSED_KEY = 'mando_update_dismissed';

// Settings defaults.
const SETTINGS_DEFAULTS = {
  v: SETTINGS_VERSION,
  trackpadSpeed: 2.0,      // cursor pixels per finger pixel
  fineFactor: 0.25,        // multiplier while Precision is on
  mirrorQuality: 70,       // base JPEG quality of the mirror stream
  mirrorWidth: 'auto',     // 'auto' (this phone) or 720/1280/1920
  scrollSpeed: 'standard', // scroll bar speed multiplier: slow | standard | fast
  vibration: true,
  wakeLock: true,
  autoKeyboard: true      // open the keyboard when a click lands on a text field
};
const settings = loadSettings();
let wakeLock = null;       // current Screen Wake Lock, if any

// Mirror (live PC screen).
const MIRROR_MONITOR_KEY = 'mando_mirror_monitor';
const MIRROR_HELP_KEY = 'mando_mirror_help';
const STREAM_FPS_MAX = 60;        // frames per second asked to the server
const STREAM_FPS_FLOOR = 15;      // lowest fps requested when the phone is slow
const STREAM_QUALITY_FLOOR = 45;  // lowest JPEG quality the controller may pick
const STREAM_QUALITY_CEILING = 80; // highest quality once the phone keeps up
const STREAM_WIDTH_FLOOR = 640;   // narrowest frame ever requested
const ADAPT_WINDOW = 20;          // recent intervals kept for the average
const ADAPT_FPS_LOW = 18;         // below this painted fps: step down
const ADAPT_FPS_HIGH = 27;        // at or above this painted fps: step back up
const ADAPT_COOLDOWN_MS = 3000;   // at most one controller change every 3 s
const HTTP_304_DELAY_MS = 20;     // breath after "not modified" in the HTTP loop
const WS_RETRY_DELAYS = [500, 1000, 2000, 5000]; // reconnection backoff
const WS_FALLBACK_FAILURES = 2;   // after this many failed attempts, use HTTP
const PINCH_THRESHOLD = 12;       // px distance change to count as a pinch
const MAX_MIRROR_SCALE = 4;       // maximum inspection zoom
const TAP_MAX_MS = 350;           // a press shorter than this can be a tap
const MOVE_THRESHOLD = 12;        // px movement that turns a press into a swipe
const HOLD_MS = 380;              // long-press delay that drags the cursor

// Air mode (gyroscope).
const AIR_DEAD_ZONE = 0.4;        // ignored degrees
const AIR_GAIN = 16;              // pixels per degree and per sensitivity unit

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

const el = {};              // DOM references (filled in init)
let token = '';             // token in memory (never painted on screen)
let tab = 'power';          // visible tab
let status = null;          // last valid /api/status
let connected = null;       // null = not checked yet; true/false = last response
let shutdownEnd = 0;        // instant (ms) when the pending shutdown ends
let appsSignature = '';     // avoids repainting the app list with no changes
let statusTimer = 0;
let countdownTimer = 0;
let statusInFlight = false;   // avoids overlapping /api/status requests
let toastTimer = 0;

// Pointer sending: movements are grouped per frame and sent without waiting for
// a response (fire-and-forget), with a maximum of requests in flight.
let pointerFrame = 0;             // pending requestAnimationFrame
let pointerInFlight = 0;          // unresolved mouse requests
let lastPointerWarning = 0;

// QR card "Connect from your phone".
let qrSignature = '';
let lastQrAttempt = 0;
let qrHidden = false;

// Update awareness (Settings card + global banner).
let updateInfo = null;              // last /api/update payload
let updateCheckedOnce = false;      // the Settings card was refreshed once
let updateCardOpened = false;       // the Settings tab was opened at least once
let updateRequestSeq = 0;           // ignores stale overlapping responses
let updateBannerVersion = '';       // version shown in the banner right now
let lastStatusUpdateFetch = 0;      // throttles status-driven update fetches

// Pending pointer movement, shared by the touchpad and air mode.
const pointerPending = { dx: 0, dy: 0 };

// Touchpad state (Remote tab).
const trackpadState = {
  pointers: new Map(),       // pointerId -> last client position {x, y}
  mode: '',                  // '' | 'move' | 'scroll' | 'drag' | 'ignore'
  startX: 0,                 // first finger press position
  startY: 0,
  startT: 0,                 // first finger press time
  twoFingerT: 0,             // time the second finger landed
  moved: false,              // the finger moved past TRACKPAD_MOVE_PX
  longPressTimer: 0,
  scrollAcc: 0,              // accumulated two-finger vertical movement
  scrollLast: 0,             // last scroll request time
  scrollSent: 0,             // wheel notches sent in this gesture
  lastCenterY: 0,            // last two-finger center (scroll)
  accX: 0,                   // pending finger delta (CSS px)
  accY: 0,
  frame: 0,                  // pending requestAnimationFrame of the delta
  precision: false           // session-only Precision toggle
};

// Cursor map: union of the monitors plus the last known (or optimistic) cursor.
const cursorView = {
  valid: false,
  x0: 0,
  y0: 0,
  width: 1,
  height: 1,
  x: 0,
  y: 0,
  monitors: []                // monitor rects, used to place the pointer absolutely
};

// Absolute placement from the interactive cursor map (tap or drag).
const cursorMapState = {
  dragging: false,
  pending: null,              // {monitor, nx, ny} waiting for the next frame
  frame: 0,                   // pending requestAnimationFrame
  inFlight: 0                 // unresolved move_mouse_at requests
};

// Mirror state (live screen).
const mirror = {
  active: false,             // /api/stream loop running
  monitor: 1,
  monitorChosen: false,      // the user picked a monitor (chip or stored preference)
  width: effectiveMirrorWidth(),
  quality: settings.mirrorQuality,
  fps: STREAM_FPS_MAX,       // fps asked to the server (lowered by the adaptive controller)
  cycles: [],                // recent cycle times (ms)
  lastCycle: 0,
  etag: '',                  // ETag of the last frame (304 = nothing changed)
  paints: [],                // timestamps of frames actually painted
  currentUrl: '',            // blob URL of the painted frame
  abortController: null,
  timer: 0,
  failures: 0,
  // WebSocket transport (v1.19): frames are pushed by the server.
  transport: '',             // 'ws' while the socket works, 'http' for the fallback loop
  socket: null,              // current WebSocket, if any
  wsOpen: false,
  wsAttempts: 0,             // consecutive failed connection attempts
  reconnectTimer: 0,
  painting: false,           // a frame is being decoded and painted
  latestBlob: null,          // newest frame received while painting (older ones are dropped)
  paintedTotal: 0,           // frames painted since the loop started
  lastFrameAt: 0,            // timestamp of the last painted frame
  intervals: [],             // painted frame intervals (shown in the title)
  lastAdaptAt: 0,            // last quality/width/fps change (3 s cooldown)
  // Painter: one canvas with createImageBitmap (fallback: one <img>).
  canvasMode: false,         // true when createImageBitmap exists
  canvasContext: null,       // cached 2D context of #mirror-canvas
  frameWidth: 0,             // natural size of the last painted frame
  frameHeight: 0,
  bytesReceived: 0,          // JPEG bytes received since the loop started
  statsStartAt: 0,           // when bytesReceived started counting
  // One-finger gestures.
  pointers: new Map(),
  gesture: null,             // pending | move | drag | pinch | ignore
  startX: 0,
  startY: 0,
  startT: 0,
  moved: false,
  longPressTimer: 0,
  nx: 0.5,                   // last normalized position on the image
  ny: 0.5,
  pressing: false,           // left button pressed for dragging
  absFrame: 0,
  absInFlight: 0,
  pendingAbs: null,          // last absolute target not sent yet
  lastTapT: 0,               // to detect double taps
  // Pinch / inspection zoom.
  scale: 1,
  offsetX: 0,
  offsetY: 0,
  pinchDist: 0,
  pinchScale: 1,
  pinchCenterX: 0,
  pinchCenterY: 0,
  pinchOffsetX: 0,
  pinchOffsetY: 0,
  pinchMoved: false,
  pinchCursor: false,
  // Keyboard.
  keyboardOpen: false,
  previousText: '',
  kbCanSetValue: false
};

let keyboardChain = Promise.resolve(); // order of key actions
let lastAutoKeyboardT = 0;             // debounce for auto-opening on clicks
const AUTO_KEYBOARD_DEBOUNCE_MS = 400;
const KB_MAX_TEXT_IN_FLIGHT = 2;       // type_text requests allowed at once
let kbTextInFlight = 0;
const kbTextQueue = [];                // text still waiting for a free slot
let kbEditTimer = 0;                   // debounce for set_edit while typing
let kbEditInFlight = false;            // only one set_edit at a time
let kbEditPending = false;             // another change arrived during the flight
let kbEditFailed = false;              // set_edit refused: fall back to keys
const KB_EDIT_DEBOUNCE_MS = 80;
const KB_EDIT_MAX_LEN = 4000;          // same limit the PC uses for the field

// Air mode state.
let airActive = false;
let airBaseBeta = null;
let airBaseGamma = null;
let airBeta = null;
let airGamma = null;
let airLastBeta = null;
let airLastGamma = null;
let airSensitivity = 1.2;
let airNoDataTimer = 0;

/* ---------- Token storage ---------- */

function readStoredToken() {
  try {
    return localStorage.getItem(TOKEN_KEY) || '';
  } catch (error) {
    return '';
  }
}

function saveToken(value) {
  token = value;
  try {
    localStorage.setItem(TOKEN_KEY, value);
  } catch (error) {
    /* Storage unavailable (private mode): the token lives in memory only. */
  }
}

function clearStoredToken() {
  token = '';
  try {
    localStorage.removeItem(TOKEN_KEY);
  } catch (error) {
    /* Nothing to do. */
  }
}

/* ---------- API requests ---------- */

/* API call with the X-Token header. Always returns an object:
   { offline: true } if there was no connection, or { offline: false, status, data }. */
/**
 * Performs a fetch to the PC with the X-Token header and JSON body handling.
 * @param {string} path - API path, e.g. "/api/status".
 * @param {object} [options] - { method, headers, body }; body is JSON-serialised.
 * @returns {Promise<object>} { offline, status, data }; offline is true when
 *   the request could not be sent at all.
 */
async function apiRequest(path, options) {
  const settings = options || {};
  const headers = Object.assign({}, settings.headers || {});
  if (token) {
    headers['X-Token'] = token;
  }
  const init = {
    method: settings.method || 'GET',
    headers: headers,
    cache: 'no-store'
  };
  if (settings.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(settings.body);
  }
  try {
    const response = await fetch(path, init);
    let data = null;
    try {
      data = await response.json();
    } catch (error) {
      data = null;
    }
    return { offline: false, status: response.status, data: data };
  } catch (error) {
    return { offline: true, status: 0, data: null };
  }
}

/* User-facing text from an API response. */
function responseText(response) {
  const data = response.data || {};
  if (response.offline) {
    return 'Cannot reach the PC. Check the connection.';
  }
  if (response.status === 401) {
    return 'Invalid token.';
  }
  if (response.status === 429) {
    return 'Too many requests. Wait a moment.';
  }
  if (response.status === 403) {
    return data.error || 'Safe mode is active: power actions are blocked.';
  }
  if (data.ok) {
    return data.message || 'Done.';
  }
  return data.error || ('Error ' + response.status);
}

/* ---------- Startup ---------- */

/**
 * Bootstraps the app: caches every DOM node, wires the tab bar and the token,
 * status, QR, keyboard and update pieces, then shows the access screen or the
 * app depending on a stored or URL token.
 */
function init() {
  el.tokenScreen = $('#token-screen');
  el.app = $('#app');
  el.tokenForm = $('#token-form');
  el.tokenInput = $('#token-input');
  el.tokenError = $('#token-error');
  el.tokenNotice = $('#token-notice');

  el.machineName = $('#machine-name');
  el.machineUser = $('#machine-user');
  el.connectionDot = $('#connection-dot');
  el.connectionText = $('#connection-text');
  el.safeModeBanner = $('#safe-mode-banner');
  el.forgetToken = $('#forget-token');

  el.updateBanner = $('#update-banner');
  el.updateBannerVersion = $('#update-banner-version');
  el.updateBannerLink = $('#update-banner-link');
  el.updateBannerDismiss = $('#update-banner-dismiss');

  el.tabs = $$('.tab');
  el.views = $$('.view');

  el.pendingShutdown = $('#pending-shutdown');
  el.countdown = $('#countdown');
  el.cancelShutdown = $('#cancel-shutdown');

  el.powerBattery = $('#power-battery');
  el.powerAc = $('#power-ac');
  el.powerNetwork = $('#power-network');
  el.powerUptime = $('#power-uptime');

  el.qrCard = $('#qr-card');
  el.qrImage = $('#qr-image');
  el.qrLink = $('#qr-link');
  el.qrCopy = $('#qr-copy');
  el.tokenQrCard = $('#token-qr-card');
  el.tokenQrImage = $('#token-qr-image');
  el.tokenQrLink = $('#token-qr-link');
  el.tokenQrCopy = $('#token-qr-copy');
  el.qrHide = $('#qr-hide');
  el.tokenQrHide = $('#token-qr-hide');

  el.trackpad = $('#trackpad');
  el.trackpadHint = $('#trackpad-hint');
  el.precisionToggle = $('#precision-toggle');
  el.cursorMap = $('#cursor-map');
  el.cursorDot = $('#cursor-dot');
  el.remoteHelp = $('#joystick-help');

  el.airMode = $('#air-mode');
  el.airModeToggle = $('#air-mode-toggle');
  el.airModeControls = $('#air-mode-controls');
  el.airModeNote = $('#air-mode-note');
  el.airSensitivity = $('#air-sensitivity');
  el.airSensitivityValue = $('#air-sensitivity-value');
  el.airCalibrate = $('#air-calibrate');

  el.appList = $('#app-list');
  el.appsEmpty = $('#apps-empty');
  el.openUrlForm = $('#open-url-form');
  el.urlInput = $('#url-input');

  // Mirror.
  el.viewMirror = $('#view-mirror');
  el.mirrorFrame = $('#mirror-frame');
  el.mirrorImage = $('#mirror-image');
  el.mirrorCanvas = $('#mirror-canvas');
  el.mirrorImages = $('#mirror-images');
  el.mirrorOverlay = $('#mirror-overlay');
  el.mirrorNotice = $('#mirror-notice');
  el.mirrorFps = $('#mirror-fps');
  el.monitorChips = $('#monitor-chips');
  el.mirrorFullscreen = $('#mirror-fullscreen');
  el.mirrorZoom = $('#mirror-zoom');
  el.mirrorHelpDetails = $('#mirror-help-details');
  el.mirrorExitFullscreen = $('#mirror-exit-fullscreen');
  el.mirrorHelpButton = $('#mirror-help');
  el.mirrorHelpPopup = $('#mirror-help-popup');
  el.mirrorHelpPopupClose = $('#mirror-help-popup-close');
  el.remoteFooter = $('.remote-footer');
  el.keyboardToggle = $('#keyboard-toggle');
  el.keyboardPanel = $('#keyboard-panel');
  el.keyboardInput = $('#keyboard-input');
  el.keyboardClose = $('#keyboard-close');
  el.quickKeys = $('#keyboard-panel .quick-keys');
  el.kbOverlay = $('#kb-overlay');
  el.kbInput = $('#kb-input');
  el.kbHint = $('#kb-hint');
  el.kbClose = $('#kb-close');
  el.kbQuickKeys = $('#kb-quick-keys');

  // Settings tab.
  el.settingsSpeed = $('#settings-speed');
  el.settingsSpeedValue = $('#settings-speed-value');
  el.settingsFine = $('#settings-fine');
  el.settingsFineValue = $('#settings-fine-value');
  el.settingsQuality = $('#settings-quality');
  el.settingsWidth = $('#settings-width');
  el.settingsScrollSpeed = $('#settings-scroll-speed');
  el.settingsVibration = $('#settings-vibration');
  el.settingsWake = $('#settings-wake');
  el.settingsAutoKeyboard = $('#settings-auto-keyboard');
  el.settingsMachine = $('#settings-machine');
  el.settingsVersion = $('#settings-version');
  el.settingsUrl = $('#settings-url');
  el.settingsCopy = $('#settings-copy');
  el.settingsForget = $('#settings-forget');
  el.settingsReset = $('#settings-reset');
  el.settingsUpdateVersion = $('#settings-update-version');
  el.settingsUpdateStatus = $('#settings-update-status');
  el.settingsUpdateDetail = $('#settings-update-detail');
  el.settingsUpdateDownload = $('#settings-update-download');
  el.settingsUpdateChecked = $('#settings-update-checked');
  el.settingsUpdateCheck = $('#settings-update-check');
  el.settingsUpdateCheckLabel = $('#settings-update-check-label');

  el.toast = $('#toast');

  // Access code form.
  el.tokenForm.addEventListener('submit', submitToken);

  // Header.
  el.forgetToken.addEventListener('click', forgetTokenWithConfirm);

  // Tabs (click and keyboard).
  el.tabs.forEach((button) => {
    button.addEventListener('click', () => setTab(button.dataset.tab));
    button.addEventListener('keydown', onTabKeydown);
  });

  // Static actions (power, media, screen).
  $$('[data-action]').forEach((button) => {
    button.addEventListener('click', onActionClick);
  });

  // Cancel shutdown (button of the countdown panel).
  el.cancelShutdown.addEventListener('click', async () => {
    el.cancelShutdown.disabled = true;
    try {
      await runAction('cancel_shutdown', {});
    } finally {
      el.cancelShutdown.disabled = false;
    }
  });

  // URL to open on the PC.
  el.openUrlForm.addEventListener('submit', openUrlOnPc);

  document.addEventListener('visibilitychange', onVisibilityChange);

  // Touchpad, air mode, QR card and preferences.
  initTrackpad();
  initScrollBar();
  initCursorMap();
  initRemoteHelp();
  initAirMode();
  initQrCard();
  initMirror();
  initSettings();
  initUpdateCard();

  setTab('power');

  // The desktop window's footer links open a tab directly (?tab=settings).
  const tabAliases = { remote: 'screen' };
  let wantedTab = (new URL(window.location.href).searchParams.get('tab') || '').trim();
  wantedTab = tabAliases[wantedTab] || wantedTab;
  if (wantedTab && el.tabs.some((button) => button.dataset.tab === wantedTab)) {
    setTab(wantedTab);
  }

  // Token from the magic link (?t=...), from storage or the access screen.
  const urlToken = tokenFromUrl();
  const stored = readStoredToken();
  if (stored) {
    token = stored;
    enterApp();
  } else {
    showTokenScreen(urlToken ? 'The link did not carry a valid code. Type it in by hand.' : '');
  }
}

/* If the URL carries ?t=TOKEN: store it and clean the URL (history.replaceState). */
function tokenFromUrl() {
  try {
    const url = new URL(window.location.href);
    const value = (url.searchParams.get('t') || '').trim();
    if (!value) {
      return '';
    }
    saveToken(value);
    url.searchParams.delete('t');
    window.history.replaceState(null, '', url.pathname + url.search + url.hash);
    return value;
  } catch (error) {
    return '';
  }
}

/* ---------- Access screen ---------- */

function showTokenScreen(message) {
  stopTimers();
  stopTrackpad();
  disableAirMode();
  stopStream();
  closeKeyboard();
  el.app.hidden = true;
  el.tokenScreen.hidden = false;
  el.tokenError.hidden = true;
  el.tokenInput.value = '';
  if (message) {
    el.tokenNotice.textContent = message;
    el.tokenNotice.hidden = false;
  } else {
    el.tokenNotice.textContent = '';
    el.tokenNotice.hidden = true;
  }
  // The QR card is also offered on the access screen (only on the PC).
  loadQrCard();
  if (message) {
    // Only focus if we come from an expired session (avoids opening the keyboard on load).
    setTimeout(() => el.tokenInput.focus(), 80);
  }
}

function showTokenError(text) {
  el.tokenError.textContent = text;
  el.tokenError.hidden = false;
}

/* The server answered 401: the token is no longer valid. */
function sessionExpired() {
  if (el.tokenScreen.hidden === false) {
    return; // we are already asking for the code
  }
  clearStoredToken();
  status = null;
  connected = null;
  showTokenScreen('Invalid token. Enter the new one shown on the PC.');
}

/**
 * Switches from the access screen to the main app and starts the status timer
 * plus the first status poll.
 */
function enterApp() {
  el.tokenScreen.hidden = true;
  el.app.hidden = false;
  el.tokenNotice.hidden = true;
  el.tokenError.hidden = true;
  appsSignature = '';
  startTimers();
  refreshStatus(true);
  loadQrCard();
}

/**
 * Validates the token typed on the access screen against /api/status and, on
 * success, stores it and enters the app.
 * @param {Event} event - the form submit event (prevented).
 */
async function submitToken(event) {
  event.preventDefault();
  const value = el.tokenInput.value.trim();
  if (!value) {
    showTokenError('Paste the access token.');
    return;
  }

  const previousToken = token;
  token = value;
  const response = await apiRequest('/api/status');

  if (response.status === 401) {
    token = previousToken;
    showTokenError('Wrong token. Check config.json on your PC.');
    return;
  }

  saveToken(value);
  el.tokenInput.value = '';
  el.tokenError.hidden = true;
  enterApp();

  if (response.offline) {
    toast('Code saved, but there is no connection to the PC yet.', 'error');
  } else if (response.data && response.data.ok) {
    applyStatus(response.data);
  }
}

function forgetTokenWithConfirm() {
  const sure = window.confirm('Forget the token stored on this device?');
  if (!sure) {
    return;
  }
  clearStoredToken();
  status = null;
  connected = null;
  shutdownEnd = 0;
  el.pendingShutdown.hidden = true;
  showTokenScreen('Token forgotten. Sign in again with the token shown on the PC.');
  toast('Code forgotten.', 'ok');
}

/* ---------- Status polling ---------- */

function startTimers() {
  stopTimers();
  // The interval only exists while the page is visible: onVisibilityChange stops
  // it when the browser tab is hidden and starts it again when it comes back.
  statusTimer = setInterval(() => refreshStatus(true), STATUS_INTERVAL);
  countdownTimer = setInterval(updateCountdown, 1000);
}

function stopTimers() {
  clearInterval(statusTimer);
  clearInterval(countdownTimer);
  statusTimer = 0;
  countdownTimer = 0;
}

/**
 * Polls /api/status and applies the result. Overlapping calls are skipped
 * (statusInFlight); a 401 drops back to the access screen.
 */
async function refreshStatus() {
  if (!token || statusInFlight) {
    return;
  }
  statusInFlight = true;
  try {
    const response = await apiRequest('/api/status');
    if (response.status === 401) {
      sessionExpired();
      return;
    }
    if (response.offline || !response.data || !response.data.ok) {
      const before = connected;
      markConnection(false);
      if (before !== false) {
        toast('Lost the connection to the PC. Retrying…', 'error');
      }
      return;
    }
    markConnection(true);
    applyStatus(response.data);
  } finally {
    statusInFlight = false;
  }
}

function markConnection(isConnected) {
  connected = isConnected;
  el.connectionDot.classList.toggle('connected', isConnected);
  el.connectionDot.classList.toggle('disconnected', !isConnected);
  el.connectionDot.setAttribute(
    'aria-label',
    isConnected ? 'Connected to the PC' : 'Disconnected from the PC'
  );
  el.connectionText.textContent = isConnected ? 'Online' : 'Offline';
}

/**
 * Renders a fresh /api/status payload into the header, power data, pending
 * shutdown countdown, action buttons, mirror monitor chips, cursor map and QR.
 * @param {object} data - the parsed status payload.
 */
function applyStatus(data) {
  status = data;

  // Header.
  el.machineName.textContent = data.machine || 'PC';
  el.machineUser.textContent = data.user ? 'User: ' + data.user : 'Phonemote';
  const security = data.security || {};
  el.safeModeBanner.hidden = !security.safe_mode;

  // Settings tab: connection summary (machine, server version, masked link).
  el.settingsMachine.textContent =
    'This device is connected to ' + (data.machine || 'the PC') + '.';
  el.settingsVersion.textContent = 'Version: ' + (data.version || '—');
  el.settingsUpdateVersion.textContent =
    'Phonemote v' + (data.version || '—') +
    (data.machine ? ' on ' + data.machine : '');
  renderSettingsLink();
  syncUpdateBannerFromStatus(data);

  // Power and network.
  const power = data.power || {};
  el.powerBattery.textContent = formatBattery(power);
  el.powerAc.textContent = formatPowerSource(power);
  el.powerNetwork.textContent = formatNetwork(data.network || {});
  el.powerUptime.textContent = formatDuration(data.uptime_s);

  // Pending shutdown with countdown.
  if (security.shutdown_pending) {
    const left = Number(security.seconds_left);
    const seconds = Number.isFinite(left) ? left : 20;
    shutdownEnd = Date.now() + seconds * 1000;
    el.pendingShutdown.hidden = false;
    updateCountdown();
  } else {
    shutdownEnd = 0;
    el.pendingShutdown.hidden = true;
  }

  // Button and app availability.
  updateActionButtons(data);

  // Mirror monitor chips (need status.monitors).
  updateMonitorChips();

  // Cursor map (needs status.cursor and status.monitors).
  setCursorFromStatus(data);

  // The QR card needs the network IP from the status to build the link.
  loadQrCard();
}

function formatBattery(power) {
  const percent = power.battery_pct;
  const hasPercent = typeof percent === 'number' && Number.isFinite(percent);
  if (!hasPercent) {
    return power.charging === true ? 'Charging' : '—';
  }
  const text = percent + '%';
  return power.charging === true ? text + ' (charging)' : text;
}

function formatPowerSource(power) {
  if (power.ac_connected === true) {
    return 'Plugged in';
  }
  if (power.ac_connected === false) {
    return 'On battery';
  }
  return '—';
}

function formatNetwork(network) {
  const parts = [];
  if (network.ssid) {
    parts.push(network.ssid);
  }
  if (network.ip) {
    parts.push(network.ip);
  }
  if (network.online === false) {
    parts.push('offline');
  }
  return parts.length ? parts.join(' · ') : '—';
}

function formatDuration(seconds) {
  const total = Number(seconds);
  if (!Number.isFinite(total) || total < 0) {
    return '—';
  }
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (days > 0) {
    return days + ' d ' + hours + ' h';
  }
  if (hours > 0) {
    return hours + ' h ' + minutes + ' min';
  }
  return minutes + ' min';
}

function updateCountdown() {
  if (!shutdownEnd) {
    return;
  }
  const left = Math.max(0, Math.ceil((shutdownEnd - Date.now()) / 1000));
  el.countdown.textContent = String(left);
  if (left <= 0) {
    shutdownEnd = 0;
    // The countdown is over: hide the panel and confirm with the server.
    el.pendingShutdown.hidden = true;
    setTimeout(() => refreshStatus(true), 1500);
  }
}

/* Enables or disables actions according to `status.actions` and safe mode. */
function updateActionButtons(data) {
  const actions = Array.isArray(data.actions) ? data.actions : null;
  const safeMode = !!(data.security && data.security.safe_mode);
  const blockedBySafeMode = ['shutdown', 'restart', 'sleep', 'sign_out', 'lock'];

  $$('[data-action]').forEach((button) => {
    const action = button.dataset.action;
    if (['move_mouse', 'click', 'double_click', 'media'].indexOf(action) !== -1) {
      // Mouse and media keys are not announced in `actions`; they are always allowed.
      button.disabled = false;
      return;
    }
    let allowed = actions ? actions.indexOf(action) !== -1 : true;
    if (safeMode && blockedBySafeMode.indexOf(action) !== -1) {
      allowed = false;
    }
    button.disabled = !allowed;
    if (allowed) {
      button.removeAttribute('title');
    } else {
      button.title = (safeMode && blockedBySafeMode.indexOf(action) !== -1)
        ? 'Safe mode'
        : 'Action not available on this PC';
    }
  });

  const openUrlAvailable = actions ? actions.indexOf('open_url') !== -1 : true;
  const urlButton = el.openUrlForm.querySelector('button');
  if (urlButton) {
    urlButton.disabled = !openUrlAvailable;
  }

  renderApps(data);
}

/* ---------- Apps ---------- */

/**
 * Rebuilds the Apps list from a status payload, skipping the repaint when the
 * list signature has not changed (so focus is not lost).
 * @param {object} data - the parsed status payload.
 */
function renderApps(data) {
  const apps = Array.isArray(data.apps) ? data.apps : [];
  const available = Array.isArray(data.actions)
    ? data.actions.indexOf('open_app') !== -1
    : true;

  // Signature to avoid repainting (and losing focus) when the list has not changed.
  const signature = JSON.stringify(apps.map((app) => [app && app.id, app && app.name]));
  if (signature === appsSignature) {
    return;
  }
  appsSignature = signature;

  el.appList.textContent = '';
  el.appsEmpty.hidden = apps.length > 0;

  apps.forEach((app) => {
    if (!app || !app.id) {
      return;
    }
    const name = String(app.name || app.id);
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'app-button';
    button.disabled = !available;
    button.setAttribute('aria-label', 'Open ' + name + ' on the PC');

    const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    icon.setAttribute('class', 'icon');
    icon.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', '#i-app');
    icon.appendChild(use);

    const label = document.createElement('span');
    label.textContent = name;

    button.append(icon, label);
    button.addEventListener('click', () => {
      runAction('open_app', { app: app.id });
    });
    el.appList.appendChild(button);
  });
}

function openUrlOnPc(event) {
  event.preventDefault();
  let value = el.urlInput.value.trim();
  if (!value) {
    toast('Enter a web address.', 'error');
    el.urlInput.focus();
    return;
  }
  if (!/^https?:\/\//i.test(value)) {
    value = 'https://' + value;
  }
  try {
    const url = new URL(value);
    if (url.protocol !== 'http:' && url.protocol !== 'https:') {
      throw new Error('protocol');
    }
  } catch (error) {
    toast('Invalid address: it must start with http:// or https://.', 'error');
    el.urlInput.focus();
    return;
  }
  runAction('open_url', { url: value });
}

/* ---------- Actions ---------- */

/* Extra parameters the server expects for the pressed button. */
function buttonParams(button) {
  const data = button.dataset;
  const params = {};
  if (data.key) {
    params.key = data.key;
  }
  if (data.button) {
    params.button = data.button;
  }
  if (data.dx !== undefined) {
    params.dx = Number(data.dx);
  }
  if (data.dy !== undefined) {
    params.dy = Number(data.dy);
  }
  if (data.action === 'shutdown' || data.action === 'restart') {
    params.confirm = true;
    params.seconds = 20;
  }
  if (data.action === 'sleep' || data.action === 'sign_out') {
    params.confirm = true;
  }
  return params;
}

function onActionClick(event) {
  const button = event.currentTarget;
  if (button.disabled) {
    return;
  }
  // Destructive actions: first tap asks for confirmation, second one runs it.
  if (button.dataset.confirm === 'yes' && button.dataset.waiting !== 'yes') {
    requestConfirmation(button);
    return;
  }
  cancelConfirmation(button);
  const action = button.dataset.action;
  // Mouse buttons act on the cursor: send any movement still pending first.
  if (action === 'click' || action === 'double_click') {
    flushPointer();
  }
  runAction(action, buttonParams(button));
}

function requestConfirmation(button) {
  $$('.action.waiting').forEach((other) => cancelConfirmation(other));
  const label = button.dataset.label || 'this action';
  button.dataset.waiting = 'yes';
  button.classList.add('waiting');
  button.setAttribute('aria-label', 'Are you sure? Tap again to ' + label.toLowerCase());
  button._timer = setTimeout(() => cancelConfirmation(button), CONFIRM_TIMEOUT);
  toast('Tap again to confirm: ' + label.toLowerCase(), 'warning');
}

function cancelConfirmation(button) {
  if (!button) {
    return;
  }
  clearTimeout(button._timer);
  delete button.dataset.waiting;
  button.classList.remove('waiting');
  if (button.dataset.label) {
    button.setAttribute('aria-label', button.dataset.label);
  }
}

/* Sends POST /api/action and shows the result. Returns true if the server said ok. */
/**
 * Sends one action to /api/action and refreshes the status afterwards.
 * @param {string} action - action name, e.g. "shutdown", "click", "media".
 * @param {object} [params] - extra payload merged into the request.
 * @returns {Promise<boolean>} true when the server acknowledged the action.
 */
async function runAction(action, params) {
  if (!token) {
    return false;
  }
  const body = Object.assign({ action: action }, params || {});
  const response = await apiRequest('/api/action', { method: 'POST', body: body });

  if (response.status === 401) {
    sessionExpired();
    return false;
  }

  const data = response.data || {};
  if (response.offline) {
    markConnection(false);
    toast('Could not reach the PC.', 'error');
    return false;
  }
  markConnection(true);
  toast(responseText(response), data.ok ? 'ok' : 'error');

  // Refresh the status: a shutdown shows the countdown and a cancel removes it.
  refreshStatus(true);
  // A left click may have landed on a text field: prefill the keyboard sheet.
  if (data.ok && isLeftClickAction(action, params && params.button)) {
    maybeAutoOpenKeyboard(data.keyboard);
  }
  return data.ok === true;
}

/* ---------- Local preferences (help, sensitivity) ---------- */

function readPreference(key) {
  try {
    return window.localStorage.getItem(key);
  } catch (error) {
    return null;
  }
}

function savePreference(key, value) {
  try {
    window.localStorage.setItem(key, value);
  } catch (error) {
    // No storage: the preference is lost, no big deal.
  }
}

/* ---------- Remote touchpad: relative cursor movement ---------- */

const TRACKPAD_HINT_BASE = 'Drag to move · tap to click · two fingers to scroll';

let airPermissionPending = false;

/**
 * Wires the laptop-style touchpad: pointer capture, single-finger cursor
 * movement, two-finger scrolling, precision toggle, and a blur safety stop.
 */
function initTrackpad() {
  updateTrackpadHint();
  el.trackpad.addEventListener('pointerdown', onTrackpadDown);
  el.trackpad.addEventListener('pointermove', onTrackpadMove);
  el.trackpad.addEventListener('pointerup', onTrackpadUp);
  el.trackpad.addEventListener('pointercancel', onTrackpadUp);
  el.trackpad.addEventListener('lostpointercapture', onTrackpadUp);
  el.trackpad.addEventListener('contextmenu', (event) => event.preventDefault());
  el.precisionToggle.addEventListener('click', togglePrecision);

  // If the browser pauses the page, release whatever was being dragged.
  window.addEventListener('blur', stopTrackpad);
}

/* Collapsible extras (air mode and help), collapsed by default so it never
   pushes the remote layout around. It still remembers the user's choice. */
function initRemoteHelp() {
  const stored = readPreference(REMOTE_HELP_KEY);
  el.remoteHelp.open = stored === 'open';
  el.remoteHelp.addEventListener('toggle', () => {
    savePreference(REMOTE_HELP_KEY, el.remoteHelp.open ? 'open' : 'closed');
  });
}

/* Precision toggle: session only, it slows the pointer down for fine placement. */
function togglePrecision() {
  trackpadState.precision = !trackpadState.precision;
  updateTrackpadHint();
  vibrate(8);
}

function updateTrackpadHint() {
  if (!el.trackpadHint) {
    return;
  }
  if (trackpadState.precision) {
    const speed = trackpadSpeed();
    el.trackpadHint.textContent = 'Precision on · moves at ' + speed.toFixed(2) + '× speed';
  } else {
    el.trackpadHint.textContent = TRACKPAD_HINT_BASE;
  }
  el.precisionToggle.classList.toggle('on', trackpadState.precision);
  el.precisionToggle.setAttribute('aria-pressed', trackpadState.precision ? 'true' : 'false');
}

/* Cursor pixels per finger pixel, multiplied by the Precision factor. */
function trackpadSpeed() {
  return settings.trackpadSpeed * (trackpadState.precision ? settings.fineFactor : 1);
}

/* With the keyboard panel open the pad ignores pointers to avoid ghost moves. */
function trackpadIgnored() {
  return !token || mirror.keyboardOpen;
}

/* ---------- Remote scroll bar: drag = server-side scroll loop, tap = one notch ---------- */

const scrollBar = {
  element: null,
  thumb: null,
  pointerId: null,
  dragging: false,
  holdFired: false, // the press became a drag, so a scroll loop may run
  startY: 0,
  lastY: 0,
  offset: 0,
  startTime: 0,
  timer: null,
  direction: 0, // +1 up, -1 down, 0 = no loop
  speed: 0,
  started: false, // a scroll_start was sent and still needs a scroll_stop
  startPromise: null,
  lastSentAt: 0,
  sendTimer: null
};

/**
 * Wires the draggable scroll bar (server-side scroll loop on drag, one notch
 * on tap) plus the safety stops that release it on blur/hide.
 */
function initScrollBar() {
  scrollBar.element = $('#scroll-bar');
  scrollBar.thumb = $('#scroll-thumb');
  if (!scrollBar.element || !scrollBar.thumb) {
    return;
  }
  scrollBar.element.addEventListener('pointerdown', onScrollBarDown);
  scrollBar.element.addEventListener('pointermove', onScrollBarMove);
  scrollBar.element.addEventListener('pointerup', onScrollBarUp);
  scrollBar.element.addEventListener('pointercancel', onScrollBarUp);
  scrollBar.element.addEventListener('lostpointercapture', onScrollBarUp);
  // Pressing and holding must not open the context menu on touch screens.
  scrollBar.element.addEventListener('contextmenu', (event) => event.preventDefault());
  // Safety stops: leaving the page, locking the phone, restoring the page.
  window.addEventListener('blur', stopScrollBar);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') {
      stopScrollBar();
    }
  });
  window.addEventListener('pageshow', stopScrollBar);
}

/* Pointer y -> position in -1..1, where 0 is the middle of the groove. */
function scrollOffsetAt(clientY) {
  const element = scrollBar.element;
  const rect = element.getBoundingClientRect();
  const halfThumb = scrollBar.thumb.offsetHeight / 2;
  const travel = rect.height / 2 - halfThumb;
  if (travel <= 0) {
    return 0;
  }
  const y = Math.min(rect.bottom - halfThumb, Math.max(rect.top + halfThumb, clientY));
  return Math.max(-1, Math.min(1, (y - (rect.top + rect.height / 2)) / travel));
}

/* Move the thumb; the CSS transition springs it home when dragging ends. */
function setScrollThumb(offset) {
  const rect = scrollBar.element.getBoundingClientRect();
  const travel = rect.height / 2 - scrollBar.thumb.offsetHeight / 2;
  const shift = Math.max(-travel, Math.min(travel, offset * travel));
  scrollBar.thumb.style.top = 'calc(50% + ' + shift.toFixed(1) + 'px)';
}

function onScrollBarDown(event) {
  if (event.pointerType === 'mouse' && event.button !== 0) {
    return; // only the primary button drags
  }
  if (trackpadIgnored()) {
    return; // signed out or typing: no scrolling
  }
  event.preventDefault();
  stopScrollBar(); // a new press replaces any loop that is still running
  scrollBar.pointerId = event.pointerId;
  scrollBar.dragging = true;
  scrollBar.holdFired = false;
  scrollBar.startY = event.clientY;
  scrollBar.lastY = event.clientY;
  scrollBar.offset = scrollOffsetAt(event.clientY);
  scrollBar.startTime = performance.now();
  scrollBar.element.dataset.dragging = 'yes';
  try {
    scrollBar.element.setPointerCapture(event.pointerId);
  } catch (error) {
    // Pointer capture is best effort (older WebViews).
  }
  setScrollThumb(scrollBar.offset);
  vibrate(6);
  // A quick tap stays a tap: the loop only starts after the delay or a drag.
  scrollBar.timer = window.setTimeout(() => {
    scrollBar.timer = null;
    if (!scrollBar.dragging) {
      return;
    }
    scrollBar.holdFired = true;
    applyScrollBar(scrollOffsetAt(scrollBar.lastY));
  }, SCROLL_HOLD_DELAY_MS);
}

function onScrollBarMove(event) {
  if (!scrollBar.dragging || event.pointerId !== scrollBar.pointerId) {
    return;
  }
  event.preventDefault();
  scrollBar.lastY = event.clientY;
  scrollBar.offset = scrollOffsetAt(event.clientY);
  setScrollThumb(scrollBar.offset);
  if (!scrollBar.holdFired && Math.abs(event.clientY - scrollBar.startY) > SCROLL_TAP_MOVE_PX) {
    scrollBar.holdFired = true; // moved: this is a drag, not a tap
    window.clearTimeout(scrollBar.timer);
    scrollBar.timer = null;
  }
  if (scrollBar.holdFired) {
    applyScrollBar(scrollBar.offset);
  }
}

function onScrollBarUp(event) {
  if (!scrollBar.dragging || event.pointerId !== scrollBar.pointerId) {
    return;
  }
  scrollBar.lastY = event.clientY;
  const offset = scrollOffsetAt(event.clientY);
  const wasTap = !scrollBar.holdFired;
  stopScrollBar(); // stops the loop (if any) and springs the thumb home
  if (wasTap && Math.abs(offset) >= SCROLL_DEAD_ZONE) {
    // Quick tap above the middle scrolls up, below scrolls down: one notch.
    sendScrollNotch(offset < 0 ? 1 : -1);
  }
}

/* Ends any drag/loop and springs the thumb back to the middle. */
function stopScrollBar() {
  window.clearTimeout(scrollBar.timer);
  scrollBar.timer = null;
  scrollBar.dragging = false;
  scrollBar.holdFired = false;
  scrollBar.offset = 0;
  if (scrollBar.element) {
    delete scrollBar.element.dataset.dragging;
    if (scrollBar.pointerId !== null) {
      try {
        scrollBar.element.releasePointerCapture(scrollBar.pointerId);
      } catch (error) {
        // Already released.
      }
    }
  }
  scrollBar.pointerId = null;
  if (scrollBar.thumb) {
    scrollBar.thumb.style.top = '50%';
  }
  stopScrollLoop();
}

/* Stops the server loop if one was started; never waits for its response. */
function stopScrollLoop() {
  window.clearTimeout(scrollBar.sendTimer);
  scrollBar.sendTimer = null;
  scrollBar.direction = 0;
  scrollBar.speed = 0;
  updateScrollAria();
  if (!scrollBar.started) {
    return;
  }
  scrollBar.started = false;
  const startPromise = scrollBar.startPromise;
  scrollBar.startPromise = null;
  // Wait for the scroll_start result so scroll_stop can never overtake it.
  Promise.resolve(startPromise).then(() => sendScrollAction({ action: 'scroll_stop' }));
}

/* Turn the thumb offset into a loop direction and speed. */
function applyScrollBar(offset) {
  if (Math.abs(offset) < SCROLL_DEAD_ZONE) {
    stopScrollLoop(); // dead zone: no scrolling
    return;
  }
  const direction = offset < 0 ? 1 : -1;
  const rawSpeed = Math.round(1 + 9 * Math.min(1, Math.abs(offset)));
  const factor = SCROLL_SPEED_FACTOR[settings.scrollSpeed] || 1;
  const speed = Math.max(1, Math.min(10, Math.round(rawSpeed * factor)));
  if (direction === scrollBar.direction && speed === scrollBar.speed) {
    return; // nothing changed: the running loop already has this speed
  }
  scrollBar.direction = direction;
  scrollBar.speed = speed;
  updateScrollAria();
  scheduleScrollLoop();
}

/* At most one scroll_start per SCROLL_THROTTLE_MS; the server restarts its loop. */
function scheduleScrollLoop() {
  if (scrollBar.sendTimer) {
    return; // a trailing send will pick up the latest direction/speed
  }
  const wait = Math.max(0, SCROLL_THROTTLE_MS - (performance.now() - scrollBar.lastSentAt));
  scrollBar.sendTimer = window.setTimeout(() => {
    scrollBar.sendTimer = null;
    sendScrollLoop();
  }, wait);
}

function sendScrollLoop() {
  if (!scrollBar.direction || !scrollBar.speed) {
    return;
  }
  scrollBar.lastSentAt = performance.now();
  scrollBar.started = true;
  scrollBar.startPromise = sendScrollAction({
    action: 'scroll_start',
    dy: scrollBar.direction * SCROLL_NOTCH,
    speed: scrollBar.speed
  });
}

function updateScrollAria() {
  if (scrollBar.element) {
    scrollBar.element.setAttribute('aria-valuenow', String(scrollBar.speed || 0));
  }
}

/* Fire-and-forget POST: dragging never waits for the previous response. */
async function sendScrollAction(body) {
  if (!token) {
    return;
  }
  const response = await apiRequest('/api/action', { method: 'POST', body: body });
  if (response.status === 401) {
    sessionExpired();
    return;
  }
  markConnection(!response.offline);
}

function sendScrollNotch(direction) {
  return sendScrollAction({ action: 'scroll', dy: direction * SCROLL_NOTCH });
}

function vibrate(milliseconds) {
  if (!settings.vibration) {
    return; // the user turned vibration off in Settings
  }
  try {
    if (navigator.vibrate) {
      navigator.vibrate(milliseconds);
    }
  } catch (error) {
    // Vibration unavailable: no problem.
  }
}

/**
 * Starts a touchpad gesture: the first finger becomes a cursor move (or a drag
 * after a long press), the second finger switches to two-finger scroll.
 * @param {PointerEvent} event - the pointerdown event.
 */
function onTrackpadDown(event) {
  if (trackpadIgnored()) {
    return;
  }
  event.preventDefault();
  try {
    el.trackpad.setPointerCapture(event.pointerId);
  } catch (error) {
    // Without capture the pad still works inside its area.
  }
  trackpadState.pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
  el.trackpad.classList.add('held');

  if (trackpadState.pointers.size === 1) {
    const now = performance.now();
    trackpadState.mode = '';
    trackpadState.startX = event.clientX;
    trackpadState.startY = event.clientY;
    trackpadState.startT = now;
    trackpadState.moved = false;
    trackpadState.scrollAcc = 0;
    trackpadState.scrollSent = 0;
    trackpadState.accX = 0;
    trackpadState.accY = 0;
    vibrate(6);
    // A long press without moving starts dragging (mouse_down).
    clearTimeout(trackpadState.longPressTimer);
    trackpadState.longPressTimer = setTimeout(beginTrackpadDrag, TRACKPAD_HOLD_MS);
    return;
  }

  if (trackpadState.pointers.size === 2) {
    // Second finger: no long press and no drag; this is a scroll gesture.
    clearTimeout(trackpadState.longPressTimer);
    if (trackpadState.mode === 'drag') {
      finishTrackpadDrag();
    }
    trackpadState.mode = 'scroll';
    trackpadState.twoFingerT = performance.now();
    trackpadState.moved = false;
    trackpadState.scrollAcc = 0;
    trackpadState.scrollSent = 0;
    trackpadState.lastCenterY = trackpadCenterY();
    // Anything pending from the first finger no longer applies.
    trackpadState.accX = 0;
    trackpadState.accY = 0;
    resetPointerQueue();
  }
}

/* One-finger movement: accumulate the finger delta; once it passes the
   threshold the gesture becomes a cursor move. Dragging (after a long press)
   also sends moves with the same speed. */
function onTrackpadMove(event) {
  if (!trackpadState.pointers.has(event.pointerId)) {
    return;
  }
  event.preventDefault();
  const coalesced = typeof event.getCoalescedEvents === 'function' ? event.getCoalescedEvents() : [];
  const points = coalesced.length ? coalesced : [event];
  for (let i = 0; i < points.length; i += 1) {
    const point = points[i];
    const previous = trackpadState.pointers.get(event.pointerId);
    if (!previous) {
      return;
    }
    const x = point.clientX;
    const y = point.clientY;
    trackpadState.pointers.set(event.pointerId, { x: x, y: y });
    if (trackpadState.pointers.size === 1) {
      // While a two-finger scroll lifts one finger the leftover finger must
      // not start moving the cursor or turn the gesture into a tap.
      if (trackpadState.mode === 'scroll') {
        return;
      }
      onOneFingerMove(previous.x, previous.y, x, y);
    } else if (trackpadState.pointers.size === 2) {
      onTwoFingerMove();
    }
  }
}

function onOneFingerMove(previousX, previousY, x, y) {
  const dx = x - previousX;
  const dy = y - previousY;

  if (!trackpadState.moved) {
    const travelled = Math.hypot(x - trackpadState.startX, y - trackpadState.startY);
    if (travelled > TRACKPAD_MOVE_PX) {
      trackpadState.moved = true;
      clearTimeout(trackpadState.longPressTimer);
      if (!trackpadState.mode) {
        trackpadState.mode = 'move';
      }
    }
  }

  if (trackpadState.mode === 'move' || trackpadState.mode === 'drag') {
    // The whole delta since the press is accumulated from the start, so the
    // cursor does not lag behind the finger by the threshold distance.
    trackpadState.accX += dx;
    trackpadState.accY += dy;
    scheduleTrackpadFrame();
  }
}

/* Two-finger movement: the vertical travel of the center becomes wheel notches
   (finger up = scroll down, like a laptop touchpad). */
function onTwoFingerMove() {
  const centerY = trackpadCenterY();
  const delta = trackpadState.lastCenterY - centerY;
  trackpadState.lastCenterY = centerY;
  if (!delta) {
    return;
  }
  trackpadState.scrollAcc += delta;
  const notches = Math.trunc(Math.abs(trackpadState.scrollAcc) / SCROLL_STEP_PX);
  if (notches < 1) {
    return;
  }
  const now = performance.now();
  if (now - trackpadState.scrollLast < SCROLL_THROTTLE_MS) {
    return;
  }
  const direction = trackpadState.scrollAcc < 0 ? -1 : 1;
  // Fingers moving down (positive delta) scroll up (dy>0); moving up scrolls down.
  const dy = direction * SCROLL_NOTCH;
  trackpadState.scrollAcc -= direction * SCROLL_STEP_PX;
  trackpadState.scrollLast = now;
  trackpadState.scrollSent += 1;
  sendGestureAction({ action: 'scroll', dy: dy });
}

function trackpadCenterY() {
  let sum = 0;
  let count = 0;
  trackpadState.pointers.forEach((point) => {
    sum += point.y;
    count += 1;
  });
  return count ? sum / count : 0;
}

function onTrackpadUp(event) {
  if (!trackpadState.pointers.has(event.pointerId)) {
    return;
  }
  event.preventDefault();
  trackpadState.pointers.delete(event.pointerId);
  try {
    el.trackpad.releasePointerCapture(event.pointerId);
  } catch (error) {
    /* already released */
  }

  if (trackpadState.pointers.size === 0) {
    finishTrackpadGesture();
  } else if (trackpadState.mode === 'scroll') {
    // Finger one of two lifted: keep the gesture alive until the last finger
    // goes, so a quick two-finger tap can still become a right click.
    clearTimeout(trackpadState.longPressTimer);
  } else {
    // One finger of a two-finger gesture lifted: ignore what is left so it
    // cannot turn into an accidental click or move.
    trackpadState.mode = 'ignore';
    clearTimeout(trackpadState.longPressTimer);
  }
}

function finishTrackpadGesture() {
  clearTimeout(trackpadState.longPressTimer);
  el.trackpad.classList.remove('held');

  if (trackpadState.mode === 'drag') {
    finishTrackpadDrag();
  } else if (trackpadState.mode === 'move') {
    flushTrackpadFrame();
  } else if (trackpadState.mode === 'scroll') {
    // Send the notches still pending in the accumulator: without this a small
    // scroll could be swallowed by the throttle window at the end of a gesture.
    const pending = Math.trunc(Math.abs(trackpadState.scrollAcc) / SCROLL_STEP_PX);
    if (pending > 0) {
      const direction = trackpadState.scrollAcc < 0 ? -1 : 1;
      for (let i = 0; i < pending; i += 1) {
        sendGestureAction({ action: 'scroll', dy: direction * SCROLL_NOTCH });
      }
      trackpadState.scrollSent += pending;
      trackpadState.scrollAcc = 0;
    }
    // A quick two-finger tap without scrolling is a right click.
    const duration = performance.now() - trackpadState.twoFingerT;
    if (!trackpadState.scrollSent && duration < TRACKPAD_TAP_MS) {
      sendGestureAction({ action: 'click', button: 'right' });
      vibrate(10);
    }
  } else if (trackpadState.mode === '') {
    // No movement and a short press: left click where the cursor is.
    const duration = performance.now() - trackpadState.startT;
    if (!trackpadState.moved && duration < TRACKPAD_TAP_MS) {
      flushPointer();
      sendGestureAction({ action: 'click', button: 'left' });
      vibrate(10);
    }
  }

  resetTrackpadGesture();
}

function beginTrackpadDrag() {
  if (!token || trackpadState.pointers.size !== 1 || trackpadState.moved ||
      trackpadState.mode === 'scroll' || trackpadState.mode === 'drag') {
    return;
  }
  trackpadState.mode = 'drag';
  // Pre-drag jitter (< threshold) is discarded: the drag starts from here.
  trackpadState.accX = 0;
  trackpadState.accY = 0;
  resetPointerQueue();
  el.trackpad.classList.add('dragging');
  el.trackpadHint.textContent = 'Dragging';
  vibrate(12);
  sendGestureAction({ action: 'mouse_down', button: 'left' });
}

function finishTrackpadDrag() {
  flushTrackpadFrame();
  el.trackpad.classList.remove('dragging');
  updateTrackpadHint();
  sendGestureAction({ action: 'mouse_up', button: 'left' });
}

/* Full stop: used when leaving the tab, hiding the page, opening the keyboard
   or showing the access screen. Sends mouse_up if a drag was in progress. */
function stopTrackpad() {
  clearTimeout(trackpadState.longPressTimer);
  if (trackpadState.mode === 'drag') {
    finishTrackpadDrag();
  }
  resetTrackpadGesture();
}

function resetTrackpadGesture() {
  trackpadState.pointers.clear();
  trackpadState.mode = '';
  trackpadState.moved = false;
  trackpadState.scrollAcc = 0;
  trackpadState.scrollSent = 0;
  trackpadState.accX = 0;
  trackpadState.accY = 0;
  if (trackpadState.frame) {
    window.cancelAnimationFrame(trackpadState.frame);
    trackpadState.frame = 0;
  }
  if (el.trackpad) {
    el.trackpad.classList.remove('held', 'dragging');
  }
  updateTrackpadHint();
}

/* Once per animation frame: turns the accumulated finger delta into cursor
   pixels, capped so a fast swipe cannot jump across the whole screen. */
function scheduleTrackpadFrame() {
  if (trackpadState.frame || !token) {
    return;
  }
  trackpadState.frame = window.requestAnimationFrame(processTrackpadFrame);
}

function processTrackpadFrame() {
  trackpadState.frame = 0;
  if (!token) {
    return;
  }
  if (pointerInFlight >= MAX_POINTER_IN_FLIGHT) {
    scheduleTrackpadFrame();
    return;
  }
  const speed = trackpadSpeed();
  const dx = clamp(Math.round(trackpadState.accX * speed), TRACKPAD_MAX_STEP);
  const dy = clamp(Math.round(trackpadState.accY * speed), TRACKPAD_MAX_STEP);
  if (!dx && !dy) {
    return;
  }
  // Keep the finger delta that has not become pixels yet (rounding included).
  trackpadState.accX -= dx / speed;
  trackpadState.accY -= dy / speed;
  sendPointerMove(dx, dy);
}

/* Sends the last pending delta right now (before a click or when lifting). */
function flushTrackpadFrame() {
  if (trackpadState.frame) {
    window.cancelAnimationFrame(trackpadState.frame);
    trackpadState.frame = 0;
  }
  const speed = trackpadSpeed();
  const dx = clamp(Math.round(trackpadState.accX * speed), TRACKPAD_MAX_STEP);
  const dy = clamp(Math.round(trackpadState.accY * speed), TRACKPAD_MAX_STEP);
  trackpadState.accX = 0;
  trackpadState.accY = 0;
  if (dx || dy) {
    sendPointerMove(dx, dy);
  }
}

/* One-shot gesture action (click, mouse_down, mouse_up, scroll): fire and
   forget, errors are already reported to the connection dot by sendRawAction. */
function sendGestureAction(body) {
  const request = sendRawAction(body);
  if (isLeftClickAction(body.action, body.button)) {
    maybeAutoOpenKeyboardFromResponse(request);
  } else {
    request.catch(() => {});
  }
}

/* Left-click responses can carry the focused PC field: open the sheet with it. */
function maybeAutoOpenKeyboardFromResponse(request) {
  request
    .then(async (response) => {
      if (!response || !response.ok) {
        return;
      }
      let data = null;
      try {
        data = await response.json();
      } catch (error) {
        data = null;
      }
      if (data && data.ok) {
        maybeAutoOpenKeyboard(data.keyboard);
      }
    })
    .catch(() => {});
}

/* ---------- Sending to the server ---------- */

function clamp(value, cap) {
  return Math.max(-cap, Math.min(cap, value));
}

/* Accumulates cursor pixels and asks for at most one send per animation frame. */
function accumulatePointer(dx, dy) {
  if (!dx && !dy) {
    return;
  }
  pointerPending.dx = clamp(pointerPending.dx + dx, POINTER_LIMIT);
  pointerPending.dy = clamp(pointerPending.dy + dy, POINTER_LIMIT);
  schedulePointerSend();
}

function resetPointerQueue() {
  pointerPending.dx = 0;
  pointerPending.dy = 0;
  if (pointerFrame) {
    window.cancelAnimationFrame(pointerFrame);
    pointerFrame = 0;
  }
}

function schedulePointerSend() {
  if (pointerFrame || !token) {
    return;
  }
  pointerFrame = window.requestAnimationFrame(processPointerFrame);
}

/* Once per frame at most: sends the accumulated delta if there is room in flight. */
function processPointerFrame() {
  pointerFrame = 0;
  if (!token) {
    resetPointerQueue();
    return;
  }
  if (pointerInFlight >= MAX_POINTER_IN_FLIGHT) {
    schedulePointerSend();
    return;
  }
  const dx = Math.round(pointerPending.dx);
  const dy = Math.round(pointerPending.dy);
  pointerPending.dx = 0;
  pointerPending.dy = 0;
  if (!dx && !dy) {
    return;
  }
  sendPointerMove(dx, dy);
}

/* Sends a move_mouse without waiting for the response: never blocks the finger. */
function sendPointerMove(dx, dy) {
  if (!token) {
    return;
  }
  pointerInFlight += 1;
  const promise = sendRawAction({
    action: 'move_mouse',
    dx: clamp(dx, POINTER_LIMIT),
    dy: clamp(dy, POINTER_LIMIT)
  });
  promise
    .catch(() => {})
    .finally(() => {
      pointerInFlight = Math.max(0, pointerInFlight - 1);
    });
  // Optimistic cursor map: the dot follows the finger before the next poll.
  cursorOptimisticMove(dx, dy);
}

/* ---------- Cursor map (fed by /api/status "cursor") ---------- */

function setCursorFromStatus(data) {
  const cursor = data ? data.cursor : null;
  const monitors = data && Array.isArray(data.monitors) ? data.monitors : [];
  const rects = monitors.filter((monitor) => monitor &&
    Number.isFinite(Number(monitor.x)) &&
    Number.isFinite(Number(monitor.y)) &&
    Number.isFinite(Number(monitor.width)) &&
    Number.isFinite(Number(monitor.height)));

  if (!cursor || !rects.length ||
      !Number.isFinite(Number(cursor.x)) || !Number.isFinite(Number(cursor.y))) {
    // Older server (or no monitor info): the map cannot be drawn.
    cursorView.valid = false;
    updateCursorMap();
    return;
  }

  let x0 = Infinity;
  let y0 = Infinity;
  let x1 = -Infinity;
  let y1 = -Infinity;
  rects.forEach((monitor) => {
    const x = Number(monitor.x);
    const y = Number(monitor.y);
    x0 = Math.min(x0, x);
    y0 = Math.min(y0, y);
    x1 = Math.max(x1, x + Number(monitor.width));
    y1 = Math.max(y1, y + Number(monitor.height));
  });

  cursorView.valid = true;
  cursorView.x0 = x0;
  cursorView.y0 = y0;
  cursorView.width = Math.max(1, x1 - x0);
  cursorView.height = Math.max(1, y1 - y0);
  cursorView.x = Number(cursor.x);
  cursorView.y = Number(cursor.y);
  cursorView.monitors = rects.map((monitor) => ({
    index: Number(monitor.index),
    x: Number(monitor.x),
    y: Number(monitor.y),
    width: Number(monitor.width),
    height: Number(monitor.height)
  }));
  updateCursorMap();
}

function cursorOptimisticMove(dx, dy) {
  if (!cursorView.valid) {
    return;
  }
  cursorView.x = Math.max(cursorView.x0,
    Math.min(cursorView.x0 + cursorView.width, cursorView.x + dx));
  cursorView.y = Math.max(cursorView.y0,
    Math.min(cursorView.y0 + cursorView.height, cursorView.y + dy));
  updateCursorMap();
}

function updateCursorMap() {
  if (!el.cursorMap || !el.cursorDot) {
    return;
  }
  if (!cursorView.valid || !token) {
    el.cursorMap.hidden = true;
    return;
  }
  el.cursorMap.hidden = false;
  const left = clampPercent(((cursorView.x - cursorView.x0) / cursorView.width) * 100);
  const top = clampPercent(((cursorView.y - cursorView.y0) / cursorView.height) * 100);
  el.cursorDot.style.left = left.toFixed(2) + '%';
  el.cursorDot.style.top = top.toFixed(2) + '%';
}

function clampPercent(value) {
  if (!Number.isFinite(value)) {
    return 50;
  }
  return Math.max(0, Math.min(100, value));
}

/* ---------- Interactive cursor map: place the pointer anywhere ---------- */

/**
 * Wires the interactive cursor map, which places the pointer anywhere on the
 * virtual desktop by tapping or dragging.
 */
function initCursorMap() {
  if (!el.cursorMap) {
    return;
  }
  el.cursorMap.addEventListener('pointerdown', onCursorMapDown);
  el.cursorMap.addEventListener('pointermove', onCursorMapDrag);
  el.cursorMap.addEventListener('pointerup', onCursorMapUp);
  el.cursorMap.addEventListener('pointercancel', onCursorMapUp);
}

/* The map cannot be used until the server tells where the monitors are. */
function cursorMapIgnored() {
  return !token || mirror.keyboardOpen || !cursorView.valid || !cursorView.monitors.length;
}

function onCursorMapDown(event) {
  if (cursorMapIgnored()) {
    return;
  }
  event.preventDefault();
  cursorMapState.dragging = true;
  try {
    el.cursorMap.setPointerCapture(event.pointerId);
  } catch (error) {
    // Pointer capture unavailable: the move/up events still arrive.
  }
  placeCursorFromPointer(event);
}

function onCursorMapDrag(event) {
  if (!cursorMapState.dragging) {
    return;
  }
  event.preventDefault();
  if (cursorMapIgnored()) {
    stopCursorMapDrag(event);
    return;
  }
  placeCursorFromPointer(event);
}

function onCursorMapUp(event) {
  if (!cursorMapState.dragging) {
    return;
  }
  stopCursorMapDrag(event);
}

function stopCursorMapDrag(event) {
  cursorMapState.dragging = false;
  try {
    el.cursorMap.releasePointerCapture(event.pointerId);
  } catch (error) {
    // The capture was already released.
  }
}

/* Converts a touch on the map into a desk position and an absolute command. */
function placeCursorFromPointer(event) {
  const rect = el.cursorMap.getBoundingClientRect();
  if (!rect.width || !rect.height) {
    return;
  }
  const px = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
  const py = Math.min(1, Math.max(0, (event.clientY - rect.top) / rect.height));
  const deskX = cursorView.x0 + px * cursorView.width;
  const deskY = cursorView.y0 + py * cursorView.height;
  const target = monitorAt(deskX, deskY);
  if (!target) {
    return;
  }
  const nx = Math.min(1, Math.max(0, (deskX - target.x) / target.width));
  const ny = Math.min(1, Math.max(0, (deskY - target.y) / target.height));
  // Optimistic dot: it follows the finger before the next status poll.
  cursorView.x = deskX;
  cursorView.y = deskY;
  updateCursorMap();
  queueCursorMapAction(target.index, nx, ny);
}

/* Monitor under a desk point; the nearest one if the point falls in a gap. */
function monitorAt(x, y) {
  const monitors = cursorView.monitors;
  for (let i = 0; i < monitors.length; i += 1) {
    const monitor = monitors[i];
    if (x >= monitor.x && x < monitor.x + monitor.width &&
        y >= monitor.y && y < monitor.y + monitor.height) {
      return monitor;
    }
  }
  let best = null;
  let bestDistance = Infinity;
  monitors.forEach((monitor) => {
    const cx = monitor.x + monitor.width / 2;
    const cy = monitor.y + monitor.height / 2;
    const distance = (x - cx) * (x - cx) + (y - cy) * (y - cy);
    if (distance < bestDistance) {
      bestDistance = distance;
      best = monitor;
    }
  });
  return best;
}

/* At most one absolute request per frame, never more than 3 in flight; only
   the last position matters, so intermediate frames are dropped. */
function queueCursorMapAction(monitor, nx, ny) {
  cursorMapState.pending = { monitor: monitor, nx: nx, ny: ny };
  if (!cursorMapState.frame) {
    cursorMapState.frame = window.requestAnimationFrame(sendCursorMapFrame);
  }
}

function sendCursorMapFrame() {
  cursorMapState.frame = 0;
  if (!cursorMapState.pending) {
    return;
  }
  if (!token) {
    cursorMapState.pending = null;
    return;
  }
  if (cursorMapState.inFlight >= MAX_POINTER_IN_FLIGHT) {
    cursorMapState.frame = window.requestAnimationFrame(sendCursorMapFrame);
    return;
  }
  const next = cursorMapState.pending;
  cursorMapState.pending = null;
  cursorMapState.inFlight += 1;
  sendRawAction({
    action: 'move_mouse_at',
    monitor: next.monitor,
    nx: next.nx,
    ny: next.ny
  })
    .catch(() => {})
    .finally(() => {
      cursorMapState.inFlight = Math.max(0, cursorMapState.inFlight - 1);
    });
}

/* Sends the pending movement right now (used before a click). */
function flushPointer() {
  if (pointerFrame) {
    window.cancelAnimationFrame(pointerFrame);
    pointerFrame = 0;
  }
  const dx = Math.round(pointerPending.dx);
  const dy = Math.round(pointerPending.dy);
  pointerPending.dx = 0;
  pointerPending.dy = 0;
  if (dx || dy) {
    sendPointerMove(dx, dy);
  }
}

/* POST /api/action with X-Token, without waiting for the response body. */
async function sendRawAction(body) {
  try {
    const response = await fetch('/api/action', {
      method: 'POST',
      cache: 'no-store',
      headers: {
        'Content-Type': 'application/json',
        'X-Token': token
      },
      body: JSON.stringify(body)
    });
    if (response.status === 401) {
      sessionExpired();
      return response;
    }
    if (response.status === 429) {
      resetPointerQueue();
      warnPointer('Too many requests. Wait a moment.', 'warning');
      return response;
    }
    if (response.status === 403) {
      let data = null;
      try {
        data = await response.json();
      } catch (error) {
        data = null;
      }
      warnPointer((data && data.error) || 'Action blocked by safe mode.', 'error');
      return response;
    }
    if (response.status >= 500) {
      warnPointer('The PC could not process the command.', 'error');
    }
    if (connected !== true) {
      markConnection(true);
    }
    return response;
  } catch (error) {
    // No network: discard what is pending so a useless queue is not carried over.
    resetPointerQueue();
    warnPointer('Could not move the pointer. Check the connection.', 'error');
    throw error;
  }
}

function warnPointer(text, type) {
  const now = Date.now();
  if (now - lastPointerWarning < 4000) {
    return;
  }
  lastPointerWarning = now;
  toast(text, type || 'error');
}

/* ---------- Air mode (gyroscope) ---------- */

/**
 * Sets up air mode (gyroscope pointer): hides it when the browser has no
 * orientation API, restores the saved sensitivity, and wires the toggle,
 * calibrate and sensitivity controls.
 */
function initAirMode() {
  if (typeof window.DeviceOrientationEvent === 'undefined') {
    el.airMode.hidden = true;
    return;
  }
  el.airMode.hidden = false;

  const stored = Number(readPreference(AIR_SENSITIVITY_KEY));
  if (Number.isFinite(stored) && stored >= 0.5 && stored <= 3) {
    airSensitivity = stored;
  }
  el.airSensitivity.value = String(airSensitivity);
  updateAirText();

  el.airModeToggle.addEventListener('click', toggleAirMode);
  el.airCalibrate.addEventListener('click', calibrateAir);
  el.airSensitivity.addEventListener('input', () => {
    airSensitivity = Number(el.airSensitivity.value) || 1.2;
    updateAirText();
    savePreference(AIR_SENSITIVITY_KEY, String(airSensitivity));
  });
}

function updateAirText() {
  const text = airSensitivity.toFixed(1) + '×';
  el.airSensitivityValue.textContent = text;
  el.airSensitivity.setAttribute('aria-valuetext', text);
}

/* iOS requires asking for permission inside the user gesture. */
function requestOrientationPermission() {
  try {
    const DOE = window.DeviceOrientationEvent;
    if (DOE && typeof DOE.requestPermission === 'function') {
      return DOE.requestPermission().then(
        (result) => (result === 'granted' ? 'granted' : 'denied'),
        () => 'error'
      );
    }
  } catch (error) {
    return Promise.resolve('error');
  }
  return Promise.resolve('granted');
}

async function toggleAirMode() {
  if (airPermissionPending) {
    return;
  }
  if (airActive) {
    disableAirMode();
    return;
  }
  airPermissionPending = true;
  el.airModeToggle.disabled = true;
  try {
    const permission = await requestOrientationPermission();
    if (permission === 'granted') {
      enableAirMode();
    } else if (permission === 'denied') {
      toast('You did not allow the gyroscope.', 'error');
    } else {
      toast('Could not turn on air mode in this browser.', 'error');
    }
  } finally {
    airPermissionPending = false;
    el.airModeToggle.disabled = false;
  }
}

function enableAirMode() {
  if (airActive) {
    return;
  }
  airActive = true;
  airBaseBeta = null;
  airBaseGamma = null;
  airBeta = null;
  airGamma = null;
  window.addEventListener('deviceorientation', onOrientation);
  updateAirSwitch(true);
  el.airModeControls.hidden = false;
  toast('Air mode on.', 'ok');

  // If the browser sends no data (e.g. desktop), it turns itself off.
  clearTimeout(airNoDataTimer);
  airNoDataTimer = setTimeout(() => {
    if (airActive && airBeta === null) {
      disableAirMode();
      toast('This browser is not sending gyroscope data.', 'error');
    }
  }, 2500);
}

function disableAirMode() {
  if (!airActive) {
    return;
  }
  airActive = false;
  clearTimeout(airNoDataTimer);
  window.removeEventListener('deviceorientation', onOrientation);
  updateAirSwitch(false);
  if (el.airModeControls) {
    el.airModeControls.hidden = true;
  }
}

function updateAirSwitch(isOn) {
  el.airModeToggle.setAttribute('aria-checked', isOn ? 'true' : 'false');
  el.airMode.classList.toggle('on', isOn);
}

function calibrateWith(beta, gamma) {
  airBaseBeta = beta;
  airBaseGamma = gamma;
  airLastBeta = beta;
  airLastGamma = gamma;
}

function calibrateAir() {
  if (!airActive) {
    return;
  }
  if (airBeta === null) {
    toast('No gyroscope data yet.', 'warning');
    return;
  }
  // Take the current posture as "center": from here on, tilting moves.
  calibrateWith(airBeta, airGamma);
  vibrate(12);
  toast('Air mode calibrated.', 'ok');
}

function onOrientation(event) {
  if (!airActive) {
    return;
  }
  const beta = Number(event.beta);
  const gamma = Number(event.gamma);
  if (!Number.isFinite(beta) || !Number.isFinite(gamma)) {
    return;
  }
  airBeta = beta;
  airGamma = gamma;
  clearTimeout(airNoDataTimer);

  if (airBaseBeta === null) {
    calibrateWith(beta, gamma);
    return;
  }

  const dGamma = Math.abs(gamma - airLastGamma) <= AIR_DEAD_ZONE ? 0 : gamma - airLastGamma;
  const dBeta = Math.abs(beta - airLastBeta) <= AIR_DEAD_ZONE ? 0 : beta - airLastBeta;
  if (!dGamma && !dBeta) {
    return;
  }
  if (dGamma) {
    airLastGamma = gamma;
  }
  if (dBeta) {
    airLastBeta = beta;
  }

  const dx = clamp(Math.round(dGamma * AIR_GAIN * airSensitivity), POINTER_LIMIT);
  const dy = clamp(Math.round(dBeta * AIR_GAIN * airSensitivity), POINTER_LIMIT);
  if (dx || dy) {
    pointerPending.dx = clamp(pointerPending.dx + dx, POINTER_LIMIT);
    pointerPending.dy = clamp(pointerPending.dy + dy, POINTER_LIMIT);
    schedulePointerSend();
  }
}

/* ---------- Mirror: live PC screen ---------- */

/**
 * Wires the Mirror tab: monitor selection, fullscreen, gesture handling, the
 * keyboard sheet and the overlay controls. The stream itself is started
 * separately by setTab()/startStream().
 */
function initMirror() {
  // Monitor remembered between visits.
  const stored = Number(readPreference(MIRROR_MONITOR_KEY));
  if (Number.isFinite(stored) && stored >= 1) {
    mirror.monitor = Math.trunc(stored);
    mirror.monitorChosen = true;
  }

  // Collapsible help: remembers whether it was open, like the controller one.
  if (el.mirrorHelpDetails) {
    const help = readPreference(MIRROR_HELP_KEY);
    if (help === 'open') {
      el.mirrorHelpDetails.open = true;
    } else if (help === 'closed') {
      el.mirrorHelpDetails.open = false;
    }
    el.mirrorHelpDetails.addEventListener('toggle', () => {
      savePreference(MIRROR_HELP_KEY, el.mirrorHelpDetails.open ? 'open' : 'closed');
    });
  }

  // Monitor chips (delegation: repainted when the status changes).
  el.monitorChips.addEventListener('click', (event) => {
    const chip = event.target.closest('.monitor-chip');
    if (!chip) {
      return;
    }
    const index = Number(chip.dataset.monitor);
    if (!Number.isFinite(index) || index === mirror.monitor) {
      return;
    }
    mirror.monitor = index;
    mirror.monitorChosen = true;
    savePreference(MIRROR_MONITOR_KEY, String(index));
    updateMonitorChips();
    restartStream();
  });

  // Fullscreen (real, or the iOS-safe pseudo-fullscreen fallback).
  el.mirrorFullscreen.addEventListener('click', toggleFullscreen);
  el.mirrorExitFullscreen.addEventListener('click', exitMirrorFullscreen);
  el.mirrorHelpButton.addEventListener('click', openMirrorHelp);
  el.mirrorHelpPopupClose.addEventListener('click', closeMirrorHelp);
  // The overlay buttons float over the gesture area: never let their events
  // reach the mirror handlers (a tap there must not click the PC).
  [el.mirrorExitFullscreen, el.mirrorHelpButton].forEach((button) => {
    ['pointerdown', 'pointerup', 'pointermove', 'click'].forEach((type) => {
      button.addEventListener(type, (event) => {
        event.stopPropagation();
      });
    });
    // The frame is the gesture target: keep its own pointerdown from opening
    // a gesture in the first place.
    button.addEventListener('pointerdown', (event) => event.preventDefault());
  });
  el.mirrorHelpPopup.addEventListener('pointerdown', (event) => event.stopPropagation());
  el.mirrorHelpPopup.addEventListener('pointerup', (event) => event.stopPropagation());
  el.mirrorHelpPopup.addEventListener('click', (event) => {
    event.stopPropagation();
    // Backdrop tap closes; taps on the panel do not.
    if (event.target === el.mirrorHelpPopup) {
      closeMirrorHelp();
    }
  });
  document.addEventListener('fullscreenchange', handleFullscreenChange);
  document.addEventListener('keydown', onMirrorHelpKeydown);

  // Gestures over the mirror.
  el.mirrorFrame.addEventListener('pointerdown', onMirrorDown);
  el.mirrorFrame.addEventListener('pointermove', onMirrorMove);
  el.mirrorFrame.addEventListener('pointerup', onMirrorUp);
  el.mirrorFrame.addEventListener('pointercancel', onMirrorUp);
  el.mirrorFrame.addEventListener('contextmenu', (event) => event.preventDefault());

  // Keyboard sheet (the ⌨ button opens it; clicks on text fields auto-open it).
  el.keyboardToggle.addEventListener('click', toggleKeyboard);
  el.kbClose.addEventListener('click', closeKeyboard);
  el.kbInput.addEventListener('input', onKeyboardInput);
  el.kbInput.addEventListener('keydown', onKeyboardKeydown);
  el.kbQuickKeys.addEventListener('click', (event) => {
    const button = event.target.closest('[data-key]');
    if (!button) {
      return;
    }
    onKeyboardQuickKey(button.dataset.key);
  });
  el.kbOverlay.addEventListener('click', (event) => {
    if (event.target === el.kbOverlay) {
      closeKeyboard();
    }
  });
  // The legacy panel is never shown anymore, but its ids stay wired.
  el.keyboardClose.addEventListener('click', closeKeyboard);
  el.quickKeys.addEventListener('click', (event) => {
    const button = event.target.closest('[data-key]');
    if (!button) {
      return;
    }
    queueKey(button.dataset.key);
  });

  // If the window loses focus mid-gesture, it is cancelled cleanly.
  window.addEventListener('blur', () => {
    if (mirror.gesture || mirror.pressing) {
      cancelMirrorGesture();
    }
  });
}

/* ----- Monitor chips ----- */

function updateMonitorChips() {
  const monitorBefore = mirror.monitor;
  const monitors = status && Array.isArray(status.monitors) ? status.monitors : [];
  const list = monitors.filter((monitor) => monitor && Number.isFinite(Number(monitor.index)));

  // With zero or one monitor there is nothing to choose.
  el.monitorChips.hidden = list.length < 2;

  // If the user has not chosen yet, use the primary monitor (the taskbar one);
  // same if the chosen one no longer exists.
  if (list.length === 0) {
    mirror.monitor = 1;
  } else if (!mirror.monitorChosen || !list.some((monitor) => Number(monitor.index) === mirror.monitor)) {
    const primary = list.find((monitor) => monitor.primary === true);
    mirror.monitor = Number((primary || list[0]).index);
  }

  el.monitorChips.textContent = '';
  list.forEach((monitor) => {
    const index = Number(monitor.index);
    const chip = document.createElement('button');
    chip.type = 'button';
    chip.className = 'monitor-chip';
    chip.dataset.monitor = String(index);
    chip.setAttribute('aria-pressed', index === mirror.monitor ? 'true' : 'false');
    chip.setAttribute('aria-label', 'View monitor ' + index + (monitor.primary ? ' (primary)' : ''));
    chip.textContent = String(index);
    el.monitorChips.appendChild(chip);
  });

  // If the chosen monitor changed and the loop is active, it must start over.
  if (monitorBefore !== mirror.monitor && mirror.active) {
    restartStream();
  }
}

/* ----- /api/stream loop (one request per frame, no overlap) ----- */

/* ----- Mirror transport: WebSocket first, HTTP loop as fallback ----- */

/* ?transport=http in the URL forces the old HTTP loop (useful to test the
   fallback without a broken server). */
function forcedHttpTransport() {
  return /[?&]transport=http(?:&|$)/i.test(window.location.search);
}

function streamQuery() {
  return 'monitor=' + mirror.monitor + '&width=' + mirror.width +
    '&quality=' + mirror.quality + '&fps=' + mirror.fps;
}

/**
 * Starts the live screen stream when the Mirror tab is visible, choosing the
 * WebSocket transport first and the HTTP loop as fallback.
 */
function startStream() {
  if (!token || mirror.active || tab !== 'mirror' || document.visibilityState !== 'visible') {
    return;
  }
  mirror.active = true;
  mirror.failures = 0;
  mirror.cycles = [];
  mirror.paints = [];
  mirror.intervals = [];
  mirror.lastAdaptAt = 0;
  mirror.lastFrameAt = 0;
  mirror.paintedTotal = 0;
  mirror.painting = false;
  mirror.latestBlob = null;
  mirror.wsAttempts = 0;
  mirror.etag = '';
  // The canvas painter is the fast path; a missing createImageBitmap keeps the
  // old single-image fallback (el.mirrorImages gets the --img class there).
  mirror.canvasMode = typeof window.createImageBitmap === 'function';
  mirror.frameWidth = 0;
  mirror.frameHeight = 0;
  mirror.bytesReceived = 0;
  mirror.statsStartAt = performance.now();
  showMirrorNotice('Connecting to the screen…');
  updateFps(0);
  if (typeof window.WebSocket === 'function' && !forcedHttpTransport()) {
    startSocket();
  } else {
    startHttpLoop();
  }
}

function stopStream() {
  if (!mirror.active) {
    stopSocket();
    return;
  }
  mirror.active = false;
  clearTimeout(mirror.timer);
  mirror.timer = 0;
  stopSocket();
  if (mirror.abortController) {
    try {
      mirror.abortController.abort();
    } catch (error) {
      /* nothing */
    }
    mirror.abortController = null;
  }
  releaseMirrorUrl();
  cancelMirrorGesture();
  updateFps(0);
}

function restartStream() {
  stopStream();
  startStream();
}

/* Opens /api/mirror/ws. Frames arrive as binary Blobs only when the screen
   changes; the server answers ping frames on its own (the browser API hides
   them). A failed connection is retried with backoff and, after two failed
   attempts, the client falls back to the old /api/stream loop. */
/**
 * Opens the /api/mirror/ws WebSocket. Frames arrive as binary JPEG Blobs only
 * when the screen changes; a failed connection retries with backoff and, after
 * two attempts, falls back to the HTTP loop.
 */
function startSocket() {
  stopSocket();
  if (!mirror.active || !token) {
    return;
  }
  mirror.transport = 'ws';
  const scheme = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const url = scheme + '//' + window.location.host + '/api/mirror/ws?t=' +
    encodeURIComponent(token) + '&' + streamQuery() + '&format=jpeg';
  let socket;
  try {
    socket = new WebSocket(url);
  } catch (error) {
    fallbackToHttp();
    return;
  }
  socket.binaryType = 'blob';
  mirror.socket = socket;

  socket.addEventListener('open', () => {
    if (mirror.socket !== socket) {
      return;
    }
    mirror.wsOpen = true;
    mirror.wsAttempts = 0;
    mirror.failures = 0;
    hideMirrorNotice();
    updateFps(performance.now());
  });

  socket.addEventListener('message', (event) => {
    if (mirror.socket !== socket || !mirror.active) {
      return;
    }
    // Text frames are server control messages; only binary frames are images.
    if (typeof event.data === 'string' || !event.data) {
      return;
    }
    handleSocketFrame(event.data);
  });

  socket.addEventListener('error', () => {
    if (mirror.socket !== socket) {
      return;
    }
    scheduleSocketRetry(socket);
  });

  socket.addEventListener('close', (event) => {
    if (mirror.socket !== socket) {
      return;
    }
    if (event && event.code === 4401) {
      stopStream();
      sessionExpired();
      return;
    }
    scheduleSocketRetry(socket);
  });
}

function stopSocket() {
  clearTimeout(mirror.reconnectTimer);
  mirror.reconnectTimer = 0;
  const socket = mirror.socket;
  mirror.socket = null;
  mirror.wsOpen = false;
  if (socket) {
    try {
      socket.close(1000, 'leaving');
    } catch (error) {
      /* already closed */
    }
  }
}

function scheduleSocketRetry(socket) {
  if (mirror.socket !== socket) {
    return;
  }
  mirror.socket = null;
  mirror.wsOpen = false;
  if (!mirror.active) {
    return;
  }
  mirror.wsAttempts += 1;
  if (mirror.wsAttempts >= WS_FALLBACK_FAILURES) {
    // No WebSocket support on this server/browser: keep the HTTP loop.
    fallbackToHttp();
    return;
  }
  showMirrorNotice('Connecting to the screen…');
  updateFps(0);
  const delay = WS_RETRY_DELAYS[Math.min(mirror.wsAttempts - 1, WS_RETRY_DELAYS.length - 1)];
  clearTimeout(mirror.reconnectTimer);
  mirror.reconnectTimer = setTimeout(() => {
    if (mirror.active && tab === 'mirror') {
      startSocket();
    }
  }, delay);
}

function fallbackToHttp() {
  if (!mirror.active) {
    return;
  }
  stopSocket();
  mirror.wsAttempts = 0;
  startHttpLoop();
}

function startHttpLoop() {
  mirror.transport = 'http';
  mirror.failures = 0;
  requestFrame();
}

/* Receives one binary frame. While a frame is being painted only the newest
   pending one is kept: decoding more than one at a time adds lag. */
function handleSocketFrame(blob) {
  if (!blob || !blob.size) {
    return;
  }
  mirror.bytesReceived += blob.size;
  if (mirror.painting) {
    mirror.latestBlob = blob;
    return;
  }
  paintSocketBlob(blob);
}

function paintSocketBlob(blob) {
  mirror.painting = true;
  paintFrame(blob).then(() => {
    mirror.painting = false;
    if (!mirror.active) {
      return;
    }
    const now = performance.now();
    const cycle = mirror.lastFrameAt ? now - mirror.lastFrameAt : 0;
    if (cycle) {
      recordInterval(cycle);
    }
    mirror.lastFrameAt = now;
    mirror.paintedTotal += 1;
    hideMirrorNotice();
    updateFps(cycle);
    evaluateAdaptiveStream(now);
    const pending = mirror.latestBlob;
    mirror.latestBlob = null;
    if (pending && mirror.active) {
      paintSocketBlob(pending);
    }
  }).catch(() => {
    mirror.painting = false;
  });
}

function releaseMirrorUrl() {
  if (mirror.currentUrl) {
    URL.revokeObjectURL(mirror.currentUrl);
    mirror.currentUrl = '';
  }
}

/**
 * One HTTP-stream round trip: requests a single frame with the current
 * quality/width/fps, honours the ETag 304 "unchanged" answer, and paints the
 * frame before scheduling the next request (no overlap, no piled-up delay).
 */
async function requestFrame() {
  if (!mirror.active || !token) {
    return;
  }
  const controller = new AbortController();
  mirror.abortController = controller;
  const start = performance.now();
  try {
    const query = '/api/stream?monitor=' + mirror.monitor +
      '&width=' + mirror.width + '&quality=' + mirror.quality +
      '&fps=' + mirror.fps + '&_=' + Date.now();
    const headers = { 'X-Token': token };
    if (mirror.etag) {
      // If the screen did not change, the server answers 304 and sends no image.
      headers['If-None-Match'] = mirror.etag;
    }
    const response = await fetch(query, {
      headers,
      cache: 'no-store',
      signal: controller.signal
    });
    if (!mirror.active) {
      return;
    }
    if (response.status === 401) {
      stopStream();
      sessionExpired();
      return;
    }
    if (response.status === 304) {
      // The frame already on the phone is still current: no decode, no paint.
      mirror.failures = 0;
      hideMirrorNotice();
      updateFps(performance.now() - start);
      if (mirror.active) {
        // Nothing changed: wait a breath and ask again (no 120 ms floor).
        mirror.timer = setTimeout(requestFrame, HTTP_304_DELAY_MS);
      }
      return;
    }
    if (!response.ok) {
      throw new Error('stream ' + response.status);
    }
    mirror.etag = response.headers.get('ETag') || '';
    const blob = await response.blob();
    if (!mirror.active) {
      return;
    }
    if (!blob.size) {
      throw new Error('empty frame');
    }
    mirror.bytesReceived += blob.size;
    await paintFrame(blob);
    if (!mirror.active) {
      return;
    }

    // The next frame is only requested once the previous one is painted: the delay does not pile up.
    const cycle = performance.now() - start;
    mirror.lastCycle = cycle;
    mirror.cycles.push(cycle);
    if (mirror.cycles.length > ADAPT_WINDOW) {
      mirror.cycles.shift();
    }
    const now = performance.now();
    if (mirror.transport === 'ws') {
      const interval = mirror.lastFrameAt ? now - mirror.lastFrameAt : 0;
      mirror.lastFrameAt = now;
      if (interval) {
        recordInterval(interval);
      }
    } else {
      // HTTP polling: the useful latency is the request+paint cycle, not the poll gap.
      recordInterval(cycle);
    }
    mirror.paintedTotal += 1;
    hideMirrorNotice();
    updateFps(cycle);
    evaluateAdaptiveStream(now);
    if (mirror.active) {
      // No artificial pause: ask for the next frame right away. The server
      // answers 304 when the screen has not changed, and that costs ~20 ms.
      mirror.timer = setTimeout(requestFrame, 0);
    }
  } catch (error) {
    if (error && error.name === 'AbortError') {
      return;
    }
    if (!mirror.active) {
      return;
    }
    mirror.failures += 1;
    showMirrorNotice(mirror.failures > 1
      ? 'Lost the connection to the screen. Retrying…'
      : 'Connecting to the screen…');
    updateFps(0);
    mirror.timer = setTimeout(requestFrame, 2000);
  }
}

/* Paints one frame. Fast path: the JPEG is decoded off the main thread with
   createImageBitmap and drawn on one canvas (no DOM swap, no img load event).
   Fallback: the old single-image path when createImageBitmap is missing. */
/**
 * Paints one JPEG frame. Fast path: createImageBitmap decodes off the main
 * thread and draws onto one canvas; fallback: the single <img> when
 * createImageBitmap is unavailable.
 * @param {Blob} blob - the JPEG frame.
 * @returns {Promise<boolean>} resolves false when a corrupt frame was skipped.
 */
function paintFrame(blob) {
  if (!mirror.canvasMode) {
    return paintImageFrame(blob);
  }
  return createImageBitmap(blob).then((bitmap) => {
    drawFrameBitmap(bitmap);
    if (typeof bitmap.close === 'function') {
      bitmap.close();
    }
    notePaintedFrame();
    el.mirrorOverlay.classList.add('hidden');
    // One animation frame of slack lets the compositor show the new pixels
    // before the next decode starts.
    return new Promise((resolve) => window.requestAnimationFrame(resolve));
  }).catch(() => {
    // A corrupt frame is simply skipped; the next one replaces it.
    return false;
  });
}

/* Draws the decoded frame letterboxed on #mirror-canvas. The backing store
   keeps CSS pixels × DPR so the image is crisp and the interaction rectangle
   (drawnRect) stays trivially mappable. */
function drawFrameBitmap(bitmap) {
  const layer = el.mirrorImages;
  const canvas = el.mirrorCanvas;
  const width = layer.clientWidth || 1;
  const height = layer.clientHeight || 1;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const backingWidth = Math.max(1, Math.round(width * dpr));
  const backingHeight = Math.max(1, Math.round(height * dpr));
  if (canvas.width !== backingWidth || canvas.height !== backingHeight) {
    canvas.width = backingWidth;
    canvas.height = backingHeight;
  }
  if (!mirror.canvasContext) {
    mirror.canvasContext = canvas.getContext('2d', { alpha: false });
  }
  const ctx = mirror.canvasContext;
  if (!ctx) {
    // No 2D context: fall back to the image painter on the next frame.
    mirror.canvasMode = false;
    return;
  }
  mirror.frameWidth = bitmap.width;
  mirror.frameHeight = bitmap.height;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = '#000';
  ctx.fillRect(0, 0, width, height);
  const scale = Math.min(width / bitmap.width, height / bitmap.height);
  const drawWidth = bitmap.width * scale;
  const drawHeight = bitmap.height * scale;
  ctx.drawImage(bitmap, (width - drawWidth) / 2, (height - drawHeight) / 2,
    drawWidth, drawHeight);
}

/* Old painter, kept only for browsers without createImageBitmap: decode the
   JPEG in one <img> and reveal it once the load event fired. */
function paintImageFrame(blob) {
  return new Promise((resolve) => {
    const image = el.mirrorImage;
    const url = URL.createObjectURL(blob);
    const previous = mirror.currentUrl;
    let finished = false;
    const finish = () => {
      if (finished) {
        return;
      }
      finished = true;
      image.removeEventListener('load', finish);
      image.removeEventListener('error', finish);
      if (image.naturalWidth > 0) {
        mirror.frameWidth = image.naturalWidth;
        mirror.frameHeight = image.naturalHeight;
        el.mirrorImages.classList.add('mirror-images--img');
        notePaintedFrame();
      }
      mirror.currentUrl = url;
      // The previous URL is released once the browser no longer needs it.
      if (previous && previous !== url) {
        setTimeout(() => URL.revokeObjectURL(previous), 1500);
      }
      el.mirrorOverlay.classList.add('hidden');
      window.requestAnimationFrame(resolve);
    };
    image.addEventListener('load', finish);
    image.addEventListener('error', finish);
    mirror.canvasMode = false;
    image.src = url;
    // If the browser has it cached, the load event may not fire.
    if (image.complete && image.naturalWidth > 0) {
      setTimeout(finish, 0);
    }
  });
}

/* Keeps the last intervals so the title can show a meaningful average. */
function recordInterval(interval) {
  mirror.intervals.push(interval);
  if (mirror.intervals.length > ADAPT_WINDOW) {
    mirror.intervals.shift();
  }
}

/* Adaptive controller, evaluated every 3 s over the painted fps:
   - below 18 fps: quality -10 (floor 45), then width ×0.8 (16-aligned, floor
     640), then the requested fps 20 (floor 15);
   - at 27 fps or more: quality +5 (ceiling 80), then width ×1.25 up to the
     setting, then fps back to 30.
   Only one change per 3 s, and the stream reopens only if the query changed. */
/**
 * Adjusts mirror quality/width/fps to the painted frame rate: steps down below
 * ADAPT_FPS_LOW and back up at ADAPT_FPS_HIGH, at most once per cooldown, and
 * reopens the stream only when the query actually changed.
 * @param {number} now - performance.now() timestamp.
 */
function evaluateAdaptiveStream(now) {
  if (now - mirror.lastAdaptAt < ADAPT_COOLDOWN_MS) {
    return;
  }
  const fps = paintedFps(ADAPT_COOLDOWN_MS);
  // A still screen paints nothing: that is not "slow", so do not react.
  if (fps <= 0 || mirror.paintedTotal < 4) {
    return;
  }
  const targetWidth = effectiveMirrorWidth();
  let quality = mirror.quality;
  let width = mirror.width;
  let wantedFps = mirror.fps;

  if (fps < ADAPT_FPS_LOW) {
    if (quality > STREAM_QUALITY_FLOOR) {
      quality = Math.max(STREAM_QUALITY_FLOOR, quality - 10);
    } else if (width > STREAM_WIDTH_FLOOR) {
      width = alignWidth(Math.max(STREAM_WIDTH_FLOOR, Math.floor(width * 0.8)));
    } else if (wantedFps > STREAM_FPS_FLOOR) {
      wantedFps = Math.max(STREAM_FPS_FLOOR, Math.min(20, wantedFps - 5));
    }
  } else if (fps >= ADAPT_FPS_HIGH) {
    if (quality < STREAM_QUALITY_CEILING) {
      quality = Math.min(STREAM_QUALITY_CEILING, quality + 5);
    } else if (width < targetWidth) {
      width = alignWidth(Math.min(targetWidth, Math.ceil(width * 1.25)));
    } else if (wantedFps < STREAM_FPS_MAX) {
      wantedFps = STREAM_FPS_MAX;
    }
  }

  if (quality === mirror.quality && width === mirror.width && wantedFps === mirror.fps) {
    return;
  }
  mirror.quality = quality;
  mirror.width = width;
  mirror.fps = wantedFps;
  mirror.lastAdaptAt = now;
  mirror.intervals = [];
  // The query parameters are fixed per connection: reopen with the new ones.
  restartStream();
}

/* Rounds a frame width to a multiple of 16 (JPEG encoders and the server like it). */
function alignWidth(value) {
  return Math.max(STREAM_WIDTH_FLOOR, Math.round(value / 16) * 16);
}

/* Notes a frame that was really painted (304 answers paint nothing). */
function notePaintedFrame() {
  const now = performance.now();
  mirror.paints.push(now);
  if (mirror.paints.length > 60) {
    mirror.paints.shift();
  }
}

/* Painted frames per second measured from the intervals between the last
   paints (windowMs looks back that far, default 1.2 s). */
function paintedFps(windowMs) {
  const windowSize = windowMs || 1200;
  const now = performance.now();
  const recent = mirror.paints.filter((time) => now - time <= windowSize);
  if (recent.length < 2) {
    return 0;
  }
  const span = (recent[recent.length - 1] - recent[0]) / 1000;
  if (span <= 0) {
    return 0;
  }
  return Math.round((recent.length - 1) / span);
}

function updateFps() {
  el.mirrorFps.dataset.transport = mirror.transport || '';
  if (!mirror.active) {
    el.mirrorFps.textContent = 'Paused';
    el.mirrorFps.title = '';
    return;
  }
  if (!mirror.paintedTotal) {
    el.mirrorFps.textContent = 'Connecting…';
    el.mirrorFps.title = '';
    return;
  }
  const fps = paintedFps();
  const samples = mirror.intervals.length ? mirror.intervals : mirror.cycles;
  const average = samples.length
    ? samples.reduce((sum, value) => sum + value, 0) / samples.length
    : 0;
  const seconds = Math.max(0.001, (performance.now() - mirror.statsStartAt) / 1000);
  const kilobytesPerSecond = Math.round(mirror.bytesReceived / seconds / 1024);
  const transport = mirror.transport === 'ws' ? 'WebSocket' : 'HTTP';
  el.mirrorFps.textContent = (fps ? fps + ' fps' : 'Idle') + ' · ' +
    mirror.width + 'px · q' + mirror.quality;
  el.mirrorFps.title = transport + (average
    ? ' · average ' + Math.round(average) + ' ms'
    : '') + (kilobytesPerSecond
    ? ' · ' + kilobytesPerSecond + ' KB/s'
    : '');
}

function showMirrorNotice(text) {
  el.mirrorNotice.textContent = text;
  el.mirrorOverlay.classList.remove('hidden');
}

function hideMirrorNotice() {
  el.mirrorOverlay.classList.add('hidden');
}

/* ----- Fullscreen ----- */

const MIRROR_FULLSCREEN_CLASS = 'is-fullscreen';
const BODY_FULLSCREEN_CLASS = 'mirror-fullscreen-open';
let mirrorHelpOpener = null;

function isMirrorFullscreen() {
  return (
    document.fullscreenElement === el.viewMirror ||
    el.viewMirror.classList.contains(MIRROR_FULLSCREEN_CLASS)
  );
}

/* Pseudo-fullscreen fallback (iOS Safari has no Element.requestFullscreen):
   the same CSS rules apply through the .is-fullscreen class. */
function setPseudoFullscreen(on) {
  el.viewMirror.classList.toggle(MIRROR_FULLSCREEN_CLASS, on);
  updateFullscreenButton();
}

async function toggleFullscreen() {
  if (isMirrorFullscreen()) {
    await exitMirrorFullscreen();
    return;
  }
  if (document.fullscreenEnabled && el.viewMirror.requestFullscreen) {
    try {
      await el.viewMirror.requestFullscreen();
      updateFullscreenButton();
      return;
    } catch (error) {
      // Headless browsers, iframes or a denied request: use the fallback.
    }
  }
  setPseudoFullscreen(true);
}

async function exitMirrorFullscreen() {
  closeMirrorHelp();
  if (document.fullscreenElement === el.viewMirror && document.exitFullscreen) {
    try {
      await document.exitFullscreen();
    } catch (error) {
      // Already leaving fullscreen.
    }
  }
  setPseudoFullscreen(false);
  updateFullscreenButton();
}

function handleFullscreenChange() {
  // Esc or the system gesture can leave fullscreen: drop any leftover state.
  if (!document.fullscreenElement) {
    el.viewMirror.classList.remove(MIRROR_FULLSCREEN_CLASS);
    closeMirrorHelp();
  }
  updateFullscreenButton();
}

function updateFullscreenButton() {
  const isOn = isMirrorFullscreen();
  el.mirrorFullscreen.setAttribute(
    'aria-label',
    isOn ? 'Exit fullscreen' : 'View the mirror fullscreen'
  );
  el.mirrorFullscreen.title = isOn ? 'Exit fullscreen' : 'Fullscreen';
  document.body.classList.toggle(BODY_FULLSCREEN_CLASS, isOn);
}

/* Gesture help popup. */
function openMirrorHelp() {
  if (!el.mirrorHelpPopup || !el.mirrorHelpPopup.hidden) {
    return;
  }
  // Remember where to send the focus back. Programmatic clicks (and taps on
  // some browsers) do not focus the button, so fall back to it explicitly.
  mirrorHelpOpener = document.activeElement;
  if (!mirrorHelpOpener || mirrorHelpOpener === document.body || !el.viewMirror.contains(mirrorHelpOpener)) {
    mirrorHelpOpener = el.mirrorHelpButton;
  }
  el.mirrorHelpPopup.hidden = false;
  el.mirrorHelpPopupClose.focus();
}

function closeMirrorHelp() {
  if (!el.mirrorHelpPopup || el.mirrorHelpPopup.hidden) {
    return;
  }
  el.mirrorHelpPopup.hidden = true;
  if (mirrorHelpOpener && typeof mirrorHelpOpener.focus === 'function') {
    mirrorHelpOpener.focus();
  }
  mirrorHelpOpener = null;
}

function onMirrorHelpKeydown(event) {
  if (!el.mirrorHelpPopup || el.mirrorHelpPopup.hidden) {
    return;
  }
  if (event.key === 'Escape') {
    event.preventDefault();
    closeMirrorHelp();
    return;
  }
  if (event.key === 'Tab') {
    // Only one focusable control: keep the focus inside the dialog.
    event.preventDefault();
    el.mirrorHelpPopupClose.focus();
  }
}

/* ----- Coordinates: from the phone screen to the drawn image ----- */

/* Real rectangle the frame occupies (respects object-fit:contain letterboxing). */
function drawnRect() {
  if (mirror.canvasMode) {
    const rect = el.mirrorCanvas.getBoundingClientRect();
    const naturalW = mirror.frameWidth;
    const naturalH = mirror.frameHeight;
    if (!naturalW || !naturalH || !rect.width || !rect.height) {
      return { x: rect.left, y: rect.top, width: rect.width || 1, height: rect.height || 1 };
    }
    const scale = Math.min(rect.width / naturalW, rect.height / naturalH);
    const width = naturalW * scale;
    const height = naturalH * scale;
    return {
      x: rect.left + (rect.width - width) / 2,
      y: rect.top + (rect.height - height) / 2,
      width: width || 1,
      height: height || 1
    };
  }
  const image = el.mirrorImage;
  const rect = image.getBoundingClientRect();
  const naturalW = image.naturalWidth;
  const naturalH = image.naturalHeight;
  if (!naturalW || !naturalH || !rect.width || !rect.height) {
    return { x: rect.left, y: rect.top, width: rect.width || 1, height: rect.height || 1 };
  }
  const scale = Math.min(rect.width / naturalW, rect.height / naturalH);
  const width = naturalW * scale;
  const height = naturalH * scale;
  return {
    x: rect.left + (rect.width - width) / 2,
    y: rect.top + (rect.height - height) / 2,
    width: width || 1,
    height: height || 1
  };
}

function normalizePoint(clientX, clientY) {
  const rect = drawnRect();
  return {
    nx: Math.min(1, Math.max(0, (clientX - rect.x) / rect.width)),
    ny: Math.min(1, Math.max(0, (clientY - rect.y) / rect.height))
  };
}

function round3(value) {
  return Math.round(value * 1000) / 1000;
}

/* ----- Absolute action sending ----- */

/* Moves the cursor to a normalized position: one request per frame at most,
   and never more than MAX_POINTER_IN_FLIGHT unresolved (fire-and-forget). */
function moveCursorAt(nx, ny) {
  if (!token) {
    return;
  }
  mirror.pendingAbs = { nx: nx, ny: ny };
  if (mirror.absFrame) {
    return;
  }
  mirror.absFrame = window.requestAnimationFrame(sendPendingAbs);
}

function sendPendingAbs() {
  mirror.absFrame = 0;
  if (!token || !mirror.pendingAbs) {
    return;
  }
  if (mirror.absInFlight >= MAX_POINTER_IN_FLIGHT) {
    mirror.absFrame = window.requestAnimationFrame(sendPendingAbs);
    return;
  }
  const target = mirror.pendingAbs;
  mirror.pendingAbs = null;
  mirror.absInFlight += 1;
  sendRawAction({
    action: 'move_mouse_at',
    monitor: mirror.monitor,
    nx: round3(target.nx),
    ny: round3(target.ny)
  }).finally(() => {
    mirror.absInFlight = Math.max(0, mirror.absInFlight - 1);
  });
}

/* One-off absolute action (click_at, mouse_down_at, mouse_up_at). */
function absAction(action, nx, ny, button) {
  if (!token) {
    return;
  }
  const body = {
    action: action,
    monitor: mirror.monitor,
    nx: round3(nx),
    ny: round3(ny)
  };
  if (button) {
    body.button = button;
  }
  const request = sendRawAction(body);
  if (isLeftClickAction(action, button)) {
    // A click on a text field carries its content: prefill the keyboard.
    maybeAutoOpenKeyboardFromResponse(request);
  } else {
    request.catch(() => {});
  }
}

/* ----- Mirror gestures ----- */

/**
 * Starts a mirror gesture: one finger is a pending click (or drag after a long
 * press), two fingers become a pinch-to-zoom. Overlay controls are excluded.
 * @param {PointerEvent} event - the pointerdown event.
 */
function onMirrorDown(event) {
  if (!token || mirror.keyboardOpen) {
    return;
  }
  // Overlay controls (exit/help) and the help dialog are not part of the
  // gesture surface; their own handlers also stop propagation.
  if (event.target.closest('.mirror-overlay-button, #mirror-help-popup')) {
    return;
  }
  event.preventDefault();
  try {
    el.mirrorFrame.setPointerCapture(event.pointerId);
  } catch (error) {
    /* without capture the gesture still works inside the frame */
  }

  mirror.pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });

  if (mirror.pointers.size === 1) {
    const pos = normalizePoint(event.clientX, event.clientY);
    mirror.gesture = 'pending';
    mirror.startX = event.clientX;
    mirror.startY = event.clientY;
    mirror.startT = Date.now();
    mirror.moved = false;
    mirror.nx = pos.nx;
    mirror.ny = pos.ny;
    mirror.pressing = false;

    // Long press: the left button goes down and the drag starts.
    clearTimeout(mirror.longPressTimer);
    mirror.longPressTimer = setTimeout(() => {
      if (mirror.pointers.size === 1 && mirror.gesture === 'pending') {
        startMirrorDrag();
      }
    }, HOLD_MS);
  } else if (mirror.pointers.size === 2) {
    clearTimeout(mirror.longPressTimer);
    if (mirror.gesture === 'drag') {
      endMirrorDrag();
    }
    mirror.gesture = 'pinch';
    preparePinch();
  }
}

function onMirrorMove(event) {
  if (!mirror.pointers.has(event.pointerId)) {
    return;
  }
  event.preventDefault();
  mirror.pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });

  if (mirror.gesture === 'pinch' && mirror.pointers.size >= 2) {
    updatePinch();
    return;
  }
  if (mirror.gesture !== 'pending' && mirror.gesture !== 'move' && mirror.gesture !== 'drag') {
    return;
  }

  const pos = normalizePoint(event.clientX, event.clientY);
  const travel = Math.abs(event.clientX - mirror.startX) + Math.abs(event.clientY - mirror.startY);
  if (!mirror.moved && travel > MOVE_THRESHOLD) {
    mirror.moved = true;
    clearTimeout(mirror.longPressTimer);
    if (mirror.gesture === 'pending') {
      mirror.gesture = 'move'; // a sliding finger is not a click
    }
  }
  if (mirror.gesture === 'drag') {
    mirror.nx = pos.nx;
    mirror.ny = pos.ny;
    moveCursorAt(pos.nx, pos.ny);
  }
}

function onMirrorUp(event) {
  if (!mirror.pointers.has(event.pointerId)) {
    return;
  }
  event.preventDefault();
  mirror.pointers.delete(event.pointerId);
  const now = Date.now();
  const duration = now - mirror.startT;

  if (mirror.pointers.size === 1 && mirror.gesture === 'pinch') {
    // Lifting one finger of the pinch stops zooming and ignores the rest of the gesture.
    mirror.gesture = 'ignore';
    return;
  }
  if (mirror.pointers.size > 0) {
    return;
  }

  if (mirror.gesture === 'drag') {
    endMirrorDrag();
  } else if (mirror.gesture === 'pending' && duration < TAP_MAX_MS && !mirror.moved) {
    const pos = normalizePoint(event.clientX, event.clientY);
    mirror.nx = pos.nx;
    mirror.ny = pos.ny;
    absAction('click_at', pos.nx, pos.ny, 'left');
    vibrate(10);
    mirror.lastTapT = now;
  }
  finishMirrorGesture();
}

function startMirrorDrag() {
  mirror.gesture = 'drag';
  mirror.moved = true;
  mirror.pressing = true;
  absAction('mouse_down_at', mirror.nx, mirror.ny, 'left');
  vibrate(18);
  el.mirrorFrame.classList.add('dragging');
}

function endMirrorDrag() {
  if (mirror.pressing) {
    mirror.pressing = false;
    absAction('mouse_up_at', mirror.nx, mirror.ny, 'left');
  }
  el.mirrorFrame.classList.remove('dragging');
}

function finishMirrorGesture() {
  clearTimeout(mirror.longPressTimer);
  mirror.gesture = null;
  mirror.pressing = false;
  el.mirrorFrame.classList.remove('dragging');
}

function cancelMirrorGesture() {
  clearTimeout(mirror.longPressTimer);
  if (mirror.pressing) {
    endMirrorDrag();
  }
  mirror.pointers.clear();
  mirror.gesture = null;
  mirror.pendingAbs = null;
  if (mirror.absFrame) {
    window.cancelAnimationFrame(mirror.absFrame);
    mirror.absFrame = 0;
  }
  el.mirrorFrame.classList.remove('dragging');
}

/* ----- Pinch: inspection zoom and pan ----- */

function preparePinch() {
  const points = Array.from(mirror.pointers.values());
  if (points.length < 2) {
    return;
  }
  mirror.pinchDist = Math.hypot(points[1].x - points[0].x, points[1].y - points[0].y) || 1;
  mirror.pinchScale = mirror.scale;
  mirror.pinchCenterX = (points[0].x + points[1].x) / 2;
  mirror.pinchCenterY = (points[0].y + points[1].y) / 2;
  mirror.pinchOffsetX = mirror.offsetX;
  mirror.pinchOffsetY = mirror.offsetY;
  mirror.pinchMoved = false;
  mirror.pinchCursor = false;
}

function updatePinch() {
  const points = Array.from(mirror.pointers.values());
  if (points.length < 2) {
    return;
  }
  const dist = Math.hypot(points[1].x - points[0].x, points[1].y - points[0].y) || 1;
  const centerX = (points[0].x + points[1].x) / 2;
  const centerY = (points[0].y + points[1].y) / 2;
  let scale = mirror.pinchScale * (dist / mirror.pinchDist);
  scale = Math.min(MAX_MIRROR_SCALE, Math.max(1, scale));

  if (Math.abs(dist - mirror.pinchDist) > PINCH_THRESHOLD) {
    mirror.pinchMoved = true;
  }

  if (!mirror.pinchMoved) {
    // Two fingers without pinching: move the cursor to the middle (without pressing).
    if (mirror.scale <= 1.02) {
      mirror.pinchCursor = true;
      const pos = normalizePoint(centerX, centerY);
      moveCursorAt(pos.nx, pos.ny);
    }
    return;
  }

  // Zoom anchored to the point between the fingers and pan with the center.
  const factor = scale / mirror.pinchScale;
  mirror.scale = scale;
  mirror.offsetX = centerX - (mirror.pinchCenterX - mirror.pinchOffsetX) * factor;
  mirror.offsetY = centerY - (mirror.pinchCenterY - mirror.pinchOffsetY) * factor;
  applyMirrorTransform();
}

function applyMirrorTransform() {
  const layer = el.mirrorImages;
  const width = layer.clientWidth || 1;
  const height = layer.clientHeight || 1;
  const s = mirror.scale;

  // Do not show empty gaps when panning the zoomed view.
  const minX = width * (1 - s);
  const minY = height * (1 - s);
  mirror.offsetX = Math.min(0, Math.max(minX, mirror.offsetX));
  mirror.offsetY = Math.min(0, Math.max(minY, mirror.offsetY));

  layer.style.transform = s <= 1.001
    ? ''
    : 'translate(' + mirror.offsetX.toFixed(1) + 'px, ' + mirror.offsetY.toFixed(1) + 'px) scale(' + s.toFixed(3) + ')';

  el.mirrorFrame.classList.toggle('zoom', s > 1.01);
  if (s > 1.01) {
    el.mirrorZoom.hidden = false;
    el.mirrorZoom.textContent = s.toFixed(1) + '×';
  } else {
    mirror.offsetX = 0;
    mirror.offsetY = 0;
    el.mirrorZoom.hidden = true;
  }
}

/* ----- Keyboard sheet ----- */

function toggleKeyboard() {
  if (mirror.keyboardOpen) {
    closeKeyboard();
  } else {
    openKeyboardFromFocus();
  }
}

/* Manual ⌨ button: ask the PC which field has focus so the sheet opens with
   the text that is already there (nothing is sent back to the PC). */
/**
 * Asks the PC which field has focus (/api/focus) and opens the keyboard sheet
 * prefilled with that field's current text (nothing is sent back).
 */
async function openKeyboardFromFocus() {
  if (!token || mirror.keyboardOpen) {
    return;
  }
  const response = await apiRequest('/api/focus');
  if (response.status === 401) {
    sessionExpired();
    return;
  }
  const data = response.data || {};
  const keyboard = data.ok && data.keyboard && data.keyboard.editable ? data.keyboard : null;
  openKeyboardSheet(keyboard);
}

/* Opens the sheet prefilled with the PC field text (password fields stay
   empty) and the caret where the PC had it. mirror.previousText holds the
   baseline so the diff below never sends what was already there. */
/**
 * Opens the keyboard sheet prefilled with the PC field text (password fields
 * stay empty) and caret position, and pauses mirror taps / touchpad / scroll
 * so typing cannot cause ghost clicks.
 * @param {object|null} keyboard - the /api/focus keyboard payload, or null.
 */
function openKeyboardSheet(keyboard) {
  if (!token) {
    return;
  }
  mirror.keyboardOpen = true;
  cancelMirrorGesture(); // avoids ghost clicks while typing
  stopTrackpad();        // no ghost moves/clicks while typing
  stopScrollBar();       // and no runaway scrolling either

  const password = !!(keyboard && keyboard.password);
  const rawText = keyboard && !password && typeof keyboard.text === 'string' ? keyboard.text : '';
  const text = normalizeFieldText(rawText);
  // The PC placeholder is only a hint: it never becomes real field content.
  const placeholder = keyboard && !password && text === '' && typeof keyboard.placeholder === 'string'
    ? keyboard.placeholder
    : '';
  let caret = 0;
  if (!password && keyboard && Number.isFinite(Number(keyboard.caret))) {
    caret = Math.max(0, Math.min(text.length, Number(keyboard.caret)));
  }

  clearTimeout(kbEditTimer);
  kbEditInFlight = false;
  kbEditPending = false;
  kbEditFailed = false;
  mirror.kbCanSetValue = !password && !!(keyboard && keyboard.can_set_value);

  el.kbInput.value = text;
  el.kbInput.placeholder = placeholder;
  mirror.previousText = text;
  el.kbHint.hidden = true;
  el.kbHint.textContent = '';
  if (password) {
    el.kbHint.textContent = 'Password field';
    el.kbHint.hidden = false;
  } else if (keyboard && keyboard.truncated) {
    el.kbHint.textContent = 'The field is long: the beginning is not shown.';
    el.kbHint.hidden = false;
  }

  el.kbOverlay.hidden = false;
  document.body.classList.add('kb-open');
  el.keyboardToggle.setAttribute('aria-expanded', 'true');
  setTimeout(() => {
    el.kbInput.focus();
    try {
      el.kbInput.setSelectionRange(caret, caret);
    } catch (error) {
      // Some mobile browsers refuse to move the caret on a textarea.
    }
  }, 60);
}

function normalizeFieldText(text) {
  return String(text).replace(/\r\n?/g, '\n');
}

function closeKeyboard() {
  if (!mirror.keyboardOpen) {
    return;
  }
  mirror.keyboardOpen = false;
  clearTimeout(kbEditTimer);
  el.kbOverlay.hidden = true;
  document.body.classList.remove('kb-open');
  el.keyboardToggle.setAttribute('aria-expanded', 'false');
  el.kbInput.blur();
}

/* Auto-open after a left click: only editable fields, never when the user
   disabled it or a sheet is open. The debounce eats quick repeated taps. */
function maybeAutoOpenKeyboard(keyboard) {
  if (!keyboard || !keyboard.editable || !settings.autoKeyboard) {
    return;
  }
  if (mirror.keyboardOpen) {
    return;
  }
  const now = Date.now();
  if (now - lastAutoKeyboardT < AUTO_KEYBOARD_DEBOUNCE_MS) {
    return;
  }
  lastAutoKeyboardT = now;
  openKeyboardSheet(keyboard);
}

/* Only left clicks can target a text field. */
function isLeftClickAction(action, button) {
  return (action === 'click' || action === 'click_at' || action === 'double_click') &&
    (!button || button === 'left');
}

/* Every field change becomes set_edit (whole value + caret) when the PC field
   supports it; otherwise it becomes precise keystrokes. */
function onKeyboardInput() {
  if (!mirror.keyboardOpen || !token) {
    return;
  }
  const next = el.kbInput.value;
  if (next === mirror.previousText) {
    return;
  }
  if (mirror.kbCanSetValue && !kbEditFailed) {
    mirror.previousText = next;
    scheduleSetEdit();
    return;
  }
  const old = mirror.previousText;
  mirror.previousText = next;
  applyKeystrokeDiff(old, next);
}

/* Keystroke fallback: the PC caret is unknown, so a plain append/delete at the
   end only needs backspaces + type_text; an edit in the middle selects all
   (ctrl_a) and retypes the whole value, which removes the old tail instead of
   duplicating it. */
function applyKeystrokeDiff(old, next) {
  let prefix = 0;
  while (prefix < old.length && prefix < next.length && old[prefix] === next[prefix]) {
    prefix += 1;
  }
  let suffix = 0;
  while (
    suffix < old.length - prefix &&
    suffix < next.length - prefix &&
    old[old.length - 1 - suffix] === next[next.length - 1 - suffix]
  ) {
    suffix += 1;
  }

  if (suffix > 0) {
    queueKeyThenText('ctrl_a', next);
    return;
  }
  const deleted = old.length - prefix;
  for (let i = 0; i < deleted; i += 1) {
    queueKey('backspace');
  }
  queueTextInChunks(next.slice(prefix));
}

/* ctrl_a must reach the PC before the text it replaces, so this goes through
   the same serialized key chain instead of the fire-and-forget text queue. */
function queueKeyThenText(key, text) {
  if (!token) {
    return;
  }
  keyboardChain = keyboardChain
    .catch(() => {})
    .then(() => sendKeyboardAction('key', { key: key }))
    .then(() => {
      let pendingSend = Promise.resolve();
      for (let start = 0; start < text.length; start += 500) {
        const chunk = text.slice(start, start + 500);
        pendingSend = pendingSend.then(() => sendKeyboardAction('type_text', { text: chunk }));
      }
      return pendingSend;
    })
    .catch(() => {});
}

function queueTextInChunks(text) {
  for (let start = 0; start < text.length; start += 500) {
    queueText(text.slice(start, start + 500));
  }
}

/* set_edit: debounced 80 ms, one request in flight and only the latest value
   waiting behind it (typing never queues up a backlog). */
function scheduleSetEdit() {
  if (!mirror.keyboardOpen || !mirror.kbCanSetValue || kbEditFailed) {
    return;
  }
  clearTimeout(kbEditTimer);
  kbEditTimer = setTimeout(flushSetEdit, KB_EDIT_DEBOUNCE_MS);
}

function flushSetEdit() {
  if (!mirror.keyboardOpen || !mirror.kbCanSetValue || kbEditFailed || !token) {
    return;
  }
  if (kbEditInFlight) {
    kbEditPending = true;
    return;
  }
  const text = el.kbInput.value;
  if (text.length > KB_EDIT_MAX_LEN) {
    // Longer than the PC accepts: stop trying and keep the keystroke fallback.
    kbEditFailed = true;
    return;
  }
  let caret = text.length;
  if (el.kbInput.selectionStart !== null && el.kbInput.selectionStart !== undefined) {
    caret = Math.max(0, Math.min(text.length, el.kbInput.selectionStart));
  }
  mirror.previousText = text;
  kbEditInFlight = true;

  keyboardChain = keyboardChain
    .catch(() => {})
    .then(() => sendKeyboardAction('set_edit', { text: text, caret: caret }, onSetEditFailure))
    .catch(() => {})
    .finally(() => {
      kbEditInFlight = false;
      if (kbEditPending) {
        // The field changed again while this request was flying: send the
        // latest value (never a queue of intermediate ones).
        kbEditPending = false;
        flushSetEdit();
      }
    });
}

/* If set_edit is rejected (no ValuePattern, read-only field, network), warn
   once and rebuild the PC value with ctrl_a + type_text from now on. */
function onSetEditFailure() {
  if (kbEditFailed) {
    return;
  }
  kbEditFailed = true;
  kbEditPending = false;
  clearTimeout(kbEditTimer);
  toast('Exact editing is not available in this field: typing key by key.', 'warning');
  queueKeyThenText('ctrl_a', el.kbInput.value);
}

/* Special keys inside the sheet. Backspace/Delete also edit the visible text
   so what the sheet shows stays in sync with the PC field. */
function onKeyboardQuickKey(key) {
  if (!mirror.keyboardOpen || !token || !key) {
    return;
  }
  const editMode = mirror.kbCanSetValue && !kbEditFailed;
  if (key === 'backspace' || key === 'delete') {
    const value = el.kbInput.value;
    const start = el.kbInput.selectionStart === null ? value.length : el.kbInput.selectionStart;
    const end = el.kbInput.selectionEnd === null ? start : el.kbInput.selectionEnd;
    let next = value;
    let caret = start;
    if (start !== end) {
      next = value.slice(0, start) + value.slice(end);
      caret = start;
    } else if (key === 'backspace' && start > 0) {
      next = value.slice(0, start - 1) + value.slice(start);
      caret = start - 1;
    } else if (key === 'delete' && start < value.length) {
      next = value.slice(0, start) + value.slice(start + 1);
    }
    if (next !== value) {
      setKeyboardText(next, caret);
    }
    queueKey(key);
    if (editMode) {
      scheduleSetEdit(); // resync: the PC key and the local value may differ
    }
    return;
  }
  if (key === 'enter') {
    insertKeyboardText('\n');
    queueKey('enter');
    if (editMode) {
      scheduleSetEdit();
    }
    return;
  }
  // Tab and arrows only change the focus/caret on the PC.
  queueKey(key);
}

function setKeyboardText(next, caret) {
  el.kbInput.value = next;
  mirror.previousText = next;
  try {
    el.kbInput.setSelectionRange(caret, caret);
  } catch (error) {
    // Ignore: the value is already right.
  }
}

function insertKeyboardText(text) {
  const value = el.kbInput.value;
  const start = el.kbInput.selectionStart === null ? value.length : el.kbInput.selectionStart;
  const end = el.kbInput.selectionEnd === null ? start : el.kbInput.selectionEnd;
  setKeyboardText(value.slice(0, start) + text + value.slice(end), start + text.length);
}

function onKeyboardKeydown(event) {
  if (event.key === 'Enter') {
    event.preventDefault();
    insertKeyboardText('\n');
    queueKey('enter');
  } else if (event.key === 'Tab') {
    event.preventDefault();
    queueKey('tab');
  } else if (event.key === 'Escape') {
    event.preventDefault();
    closeKeyboard();
  }
}

function queueKey(key) {
  if (!token) {
    return;
  }
  keyboardChain = keyboardChain
    .catch(() => {})
    .then(() => sendKeyboardAction('key', { key: key }))
    .catch(() => {});
}

/* type_text goes out fire-and-forget with at most two requests in flight, so
   typing never waits for a round-trip; the rest waits in a small FIFO. */
function queueText(text) {
  if (!token || !text) {
    return;
  }
  kbTextQueue.push(text);
  flushKeyboardText();
}

function flushKeyboardText() {
  while (kbTextInFlight < KB_MAX_TEXT_IN_FLIGHT && kbTextQueue.length > 0) {
    const text = kbTextQueue.shift();
    kbTextInFlight += 1;
    sendKeyboardAction('type_text', { text: text })
      .catch(() => {})
      .finally(() => {
        kbTextInFlight = Math.max(0, kbTextInFlight - 1);
        flushKeyboardText();
      });
  }
}

async function sendKeyboardAction(action, params, onFailure) {
  if (!token) {
    return;
  }
  try {
    const response = await fetch('/api/action', {
      method: 'POST',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json', 'X-Token': token },
      body: JSON.stringify(Object.assign({ action: action }, params))
    });
    if (response.status === 401) {
      sessionExpired();
      return;
    }
    if (response.status === 429) {
      toast('Too many requests. Wait a moment.', 'warning');
      if (onFailure) {
        onFailure({ status: 429 });
      }
      return;
    }
    let data = null;
    try {
      data = await response.json();
    } catch (error) {
      data = null;
    }
    if (data && data.ok === false) {
      if (onFailure) {
        onFailure(data);
      } else {
        toast(data.error || 'The PC could not type.', 'error');
      }
    } else if (onFailure && !response.ok) {
      onFailure({ status: response.status });
    }
    if (connected !== true) {
      markConnection(true);
    }
  } catch (error) {
    if (onFailure) {
      onFailure(null);
    } else {
      warnPointer('Could not type on the PC. Check the connection.', 'error');
    }
  }
}

/* ---------- Client-side settings (localStorage) ---------- */

/* Reads and validates the stored settings: unknown/invalid values fall back to
   the defaults, so a corrupt entry can never break the UI. Entries from the old
   joystick schema (v1) are migrated: their joystickSpeed/joystickDeadZone keys
   are ignored and the touchpad values start from the new defaults. */
/**
 * Loads and sanitises client settings from localStorage, falling back to
 * SETTINGS_DEFAULTS and migrating older schema versions.
 * @returns {object} the resolved settings object.
 */
function loadSettings() {
  const result = Object.assign({}, SETTINGS_DEFAULTS);
  try {
    const raw = window.localStorage.getItem(SETTINGS_KEY);
    if (!raw) {
      return result;
    }
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object') {
      return result;
    }
    result.trackpadSpeed = clampSetting(parsed.trackpadSpeed, 0.5, 8, SETTINGS_DEFAULTS.trackpadSpeed, 0.1);
    result.fineFactor = clampSetting(parsed.fineFactor, 0.1, 1, SETTINGS_DEFAULTS.fineFactor, 0.05);
    result.mirrorQuality = pickSetting(parsed.mirrorQuality, [50, 70, 85], SETTINGS_DEFAULTS.mirrorQuality);
    result.mirrorWidth = pickMirrorWidth(parsed.mirrorWidth, parsed.v);
    result.scrollSpeed = ['slow', 'standard', 'fast'].indexOf(parsed.scrollSpeed) !== -1
      ? parsed.scrollSpeed
      : SETTINGS_DEFAULTS.scrollSpeed;
    result.vibration = typeof parsed.vibration === 'boolean' ? parsed.vibration : SETTINGS_DEFAULTS.vibration;
    result.wakeLock = typeof parsed.wakeLock === 'boolean' ? parsed.wakeLock : SETTINGS_DEFAULTS.wakeLock;
    result.autoKeyboard = typeof parsed.autoKeyboard === 'boolean'
      ? parsed.autoKeyboard
      : SETTINGS_DEFAULTS.autoKeyboard;
  } catch (error) {
    // Unreadable storage: keep the defaults.
  }
  return result;
}

/**
 * Persists the current settings object to localStorage (silently ignored when
 * storage is unavailable).
 */
function saveSettings() {
  try {
    window.localStorage.setItem(SETTINGS_KEY, JSON.stringify(settings));
  } catch (error) {
    // No storage: the change only lasts for this visit.
  }
}

function clampSetting(value, min, max, fallback, step) {
  const number = Number(value);
  if (!Number.isFinite(number)) {
    return fallback;
  }
  const rounded = Math.round(number / step) * step;
  // Avoid float noise like 0.30000000000000004 in the stored JSON.
  const clean = step < 1 ? Number(rounded.toFixed(2)) : rounded;
  return Math.max(min, Math.min(max, clean));
}

function pickSetting(value, allowed, fallback) {
  const number = Number(value);
  return allowed.indexOf(number) !== -1 ? number : fallback;
}

/* Mirror width: 'auto' or a fixed 720/1280/1920. Settings saved by older
   versions (v3 and below) always defaulted to 1280, so a stored 1280 there is
   migrated to 'auto'; a manual 720/1920 choice is always kept. */
function pickMirrorWidth(value, version) {
  if (value === 'auto') {
    return 'auto';
  }
  const number = Number(value);
  if ([720, 1280, 1920].indexOf(number) === -1) {
    return SETTINGS_DEFAULTS.mirrorWidth;
  }
  const storedVersion = Number(version);
  const isOld = !Number.isFinite(storedVersion) || storedVersion < SETTINGS_VERSION;
  if (isOld && number === 1280) {
    return 'auto';
  }
  return number;
}

/* Width of the mirror stream in device pixels. 'auto' matches the phone viewport
   (CSS px × DPR, capped at 2.5) rounded to a multiple of 16 and clamped to the
   contract range, which keeps the frame rate high on phones. */
function effectiveMirrorWidth() {
  if (settings.mirrorWidth !== 'auto') {
    return Number(settings.mirrorWidth);
  }
  const viewport = Math.max(window.innerWidth || 360, 320);
  const density = Math.min(window.devicePixelRatio || 1, 2.5);
  const rounded = Math.round((viewport * density) / 16) * 16;
  return Math.min(1920, Math.max(720, rounded));
}

/* Copies the stored settings into the controls (first paint and after a reset). */
function applySettingsToControls() {
  el.settingsSpeed.value = String(settings.trackpadSpeed);
  el.settingsSpeedValue.textContent = settings.trackpadSpeed.toFixed(1) + '×';
  el.settingsFine.value = String(Math.round(settings.fineFactor * 100));
  el.settingsFineValue.textContent = Math.round(settings.fineFactor * 100) + '%';
  el.settingsQuality.value = String(settings.mirrorQuality);
  el.settingsWidth.value = String(settings.mirrorWidth);
  el.settingsScrollSpeed.value = settings.scrollSpeed;
  el.settingsVibration.setAttribute('aria-checked', settings.vibration ? 'true' : 'false');
  el.settingsWake.setAttribute('aria-checked', settings.wakeLock ? 'true' : 'false');
  el.settingsAutoKeyboard.setAttribute('aria-checked', settings.autoKeyboard ? 'true' : 'false');
  updateTrackpadHint();
}

/* Full access link rebuilt in JS: the token is never painted nor stored in a
   DOM attribute, only the masked version is shown. */
function accessLink() {
  const link = phoneLink();
  if (link) {
    return link;
  }
  if (!token) {
    return '';
  }
  const port = window.location.port ? ':' + window.location.port : '';
  const protocol = window.location.protocol === 'https:' ? 'https:' : 'http:';
  return protocol + '//' + window.location.hostname + port + '/?t=' + encodeURIComponent(token);
}

function renderSettingsLink() {
  if (!el.settingsUrl) {
    return;
  }
  const link = accessLink();
  el.settingsUrl.textContent = link ? link.replace(/\?t=.*$/, '?t=••••') : '—';
}

async function copyAccessLink() {
  const link = accessLink();
  if (!link) {
    toast('There is no access link yet.', 'warning');
    return;
  }
  try {
    await navigator.clipboard.writeText(link);
    toast('Link copied to the clipboard.', 'ok');
  } catch (error) {
    // No clipboard permission: offer the link so it can be copied by hand.
    window.prompt('Copy this link on your phone:', link);
  }
}

/* ---------- Updates ---------- */

/* Versions are numeric ("1.12" / "v1.13.0"); anything else compares as equal. */
function versionParts(text) {
  const match = String(text == null ? '' : text).trim().match(/^v?(\d+(?:\.\d+)*)$/i);
  return match ? match[1].split('.').map(Number) : null;
}

function compareVersions(left, right) {
  const a = versionParts(left);
  const b = versionParts(right);
  if (!a || !b) {
    return 0;
  }
  const length = Math.max(a.length, b.length);
  for (let i = 0; i < length; i += 1) {
    const va = a[i] || 0;
    const vb = b[i] || 0;
    if (va !== vb) {
      return va > vb ? 1 : -1;
    }
  }
  return 0;
}

function cleanVersion(version) {
  const text = String(version == null ? '' : version).trim();
  if (!text) {
    return '';
  }
  return /^v/i.test(text) ? text : 'v' + text;
}

function readDismissedUpdate() {
  try {
    return localStorage.getItem(UPDATE_DISMISSED_KEY) || '';
  } catch (error) {
    return '';
  }
}

function isUpdateDismissed(version) {
  return !!version && readDismissedUpdate() === version;
}

function rememberDismissedUpdate(version) {
  try {
    localStorage.setItem(UPDATE_DISMISSED_KEY, version);
  } catch (error) {
    /* Storage unavailable: the banner just comes back on reload. */
  }
}

/* Slim banner under the header. Hidden if this exact version was dismissed. */
/**
 * Shows the shared update banner for a release, unless that release was
 * already dismissed.
 * @param {string} version - the new version string.
 * @param {string} url - the download URL.
 */
function showUpdateBanner(version, url) {
  const label = cleanVersion(version);
  if (!label || !url || isUpdateDismissed(label)) {
    hideUpdateBanner();
    return;
  }
  updateBannerVersion = label;
  el.updateBannerVersion.textContent = label;
  el.updateBannerLink.href = url;
  el.updateBanner.hidden = false;
}

function hideUpdateBanner() {
  updateBannerVersion = '';
  el.updateBanner.hidden = true;
}

function dismissUpdateBanner() {
  if (updateBannerVersion) {
    rememberDismissedUpdate(updateBannerVersion);
  }
  hideUpdateBanner();
}

/* /api/status only says "update_available"; fetch the (cached) details once
   so the banner can show which version it is. Never more than once a minute. */
/**
 * Reconciles the banner with /api/status: shows it when the PC reports an
 * update and hides a stale banner once the PC is already on (or past) it.
 * @param {object} data - the parsed status payload.
 */
function syncUpdateBannerFromStatus(data) {
  if (data.update_available === true) {
    if (updateInfo && updateInfo.available) {
      showUpdateBanner(updateInfo.latest, updateInfo.url);
      return;
    }
    if (Date.now() - lastStatusUpdateFetch > 60000) {
      lastStatusUpdateFetch = Date.now();
      refreshUpdates(false, true);
    }
    return;
  }
  // The PC no longer reports an update: a stale banner for an older release goes away.
  if (updateInfo && updateInfo.available &&
      compareVersions(data.version, updateInfo.latest) >= 0) {
    updateInfo = null;
    hideUpdateBanner();
  }
}

function formatCheckedTime(iso) {
  if (!iso) {
    return '';
  }
  const date = new Date(iso);
  if (!Number.isFinite(date.getTime())) {
    return '';
  }
  try {
    return 'Last checked ' + date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  } catch (error) {
    return '';
  }
}

function setUpdateStatus(text, state) {
  el.settingsUpdateStatus.textContent = text;
  if (state) {
    el.settingsUpdateStatus.dataset.state = state;
  } else {
    delete el.settingsUpdateStatus.dataset.state;
  }
}

function setUpdateChecking(checking) {
  el.settingsUpdateCheck.disabled = checking;
  el.settingsUpdateCheckLabel.textContent = checking ? 'Checking…' : 'Check for updates';
}

function showUpdateDetail(url) {
  if (!url) {
    el.settingsUpdateDetail.hidden = true;
    return;
  }
  el.settingsUpdateDownload.href = url;
  el.settingsUpdateDetail.hidden = false;
}

/* Fills the Settings card from an /api/update payload. */
function renderUpdateResult(data) {
  const current = cleanVersion(data.current || (status && status.version));
  const latest = cleanVersion(data.latest);
  if (data.enabled === false) {
    setUpdateStatus('Update checks are turned off on the PC.');
    showUpdateDetail('');
  } else if (data.available && latest && data.url) {
    setUpdateStatus('Update available: ' + latest, 'available');
    showUpdateDetail(data.url);
    showUpdateBanner(latest, data.url);
  } else if (data.error) {
    setUpdateStatus('Could not check for updates right now.');
    showUpdateDetail('');
  } else {
    setUpdateStatus("You're up to date" + (current ? ' (' + current + ')' : '') + '.');
    showUpdateDetail('');
  }
  const checked = formatCheckedTime(data.checked_at);
  el.settingsUpdateChecked.textContent = checked;
  el.settingsUpdateChecked.hidden = !checked;
}

/* GET /api/update. quiet: no "Checking…" spinner (status poll / first open). */
/**
 * GETs /api/update and fills the Settings updates card plus the banner.
 * @param {boolean} [force] - add ?force=1 to bypass the server cache.
 * @param {boolean} [quiet] - skip the "Checking…" spinner (status poll).
 */
async function refreshUpdates(force, quiet) {
  if (!token) {
    return;
  }
  const sequence = ++updateRequestSeq;
  if (!quiet) {
    setUpdateChecking(true);
  }
  try {
    const response = await apiRequest('/api/update' + (force ? '?force=1' : ''));
    if (sequence !== updateRequestSeq) {
      return;
    }
    if (response.status === 401) {
      sessionExpired();
      return;
    }
    const data = response.data;
    if (response.offline || !data || data.ok !== true) {
      // Endpoint missing/404, offline or server error: stay quiet and offer retry.
      setUpdateStatus('Could not check for updates right now.');
      showUpdateDetail('');
      el.settingsUpdateCheck.disabled = false;
      if (!quiet) {
        el.settingsUpdateCheckLabel.textContent = 'Try again';
      }
      return;
    }
    updateInfo = data;
    updateCheckedOnce = true;
    renderUpdateResult(data);
    setUpdateChecking(false);
  } finally {
    if (sequence !== updateRequestSeq) {
      return;
    }
    el.settingsUpdateCheck.disabled = false;
  }
}

function initUpdateCard() {
  el.settingsUpdateCheck.addEventListener('click', () => refreshUpdates(true, false));
  el.updateBannerDismiss.addEventListener('click', dismissUpdateBanner);
  // Keep the label sane if a request was cut short by a tab/token change.
  setUpdateChecking(false);
}

let autoWidthTimer = 0;

/* With the Auto image size, a rotation or window resize changes the requested
   stream width: after a short debounce, restart the stream only if the width
   actually changed. Manual 720/1280/1920 choices are never touched. */
function initAutoWidthWatcher() {
  window.addEventListener('resize', () => {
    if (settings.mirrorWidth !== 'auto') {
      return;
    }
    window.clearTimeout(autoWidthTimer);
    autoWidthTimer = window.setTimeout(() => {
      if (settings.mirrorWidth !== 'auto' || tab !== 'mirror' || !mirror.active) {
        return;
      }
      const width = effectiveMirrorWidth();
      if (width !== mirror.width) {
        mirror.width = width;
        restartStream();
      }
    }, 300);
  });
}

/**
 * Wires the Settings tab: paints stored values into the controls, persists the
 * sanitised defaults, and binds every control to its setting + saveSettings().
 */
function initSettings() {
  applySettingsToControls();
  // Persist the sanitized values on first load so the defaults are explicit.
  saveSettings();
  // Auto image size follows the phone: rotation/resize reopens the stream with
  // the new requested width once the layout settles.
  initAutoWidthWatcher();

  el.settingsSpeed.addEventListener('input', () => {
    settings.trackpadSpeed = Number(el.settingsSpeed.value) || SETTINGS_DEFAULTS.trackpadSpeed;
    el.settingsSpeedValue.textContent = settings.trackpadSpeed.toFixed(1) + '×';
    updateTrackpadHint();
    saveSettings();
  });

  el.settingsFine.addEventListener('input', () => {
    const percent = Number(el.settingsFine.value) || 25;
    settings.fineFactor = percent / 100;
    el.settingsFineValue.textContent = percent + '%';
    updateTrackpadHint();
    saveSettings();
  });

  el.settingsQuality.addEventListener('change', () => {
    settings.mirrorQuality = Number(el.settingsQuality.value);
    mirror.quality = settings.mirrorQuality;
    saveSettings();
    if (mirror.active) {
      restartStream();
    }
  });

  el.settingsWidth.addEventListener('change', () => {
    const chosen = el.settingsWidth.value;
    settings.mirrorWidth = chosen === 'auto' ? 'auto' : Number(chosen);
    mirror.width = effectiveMirrorWidth();
    saveSettings();
    if (mirror.active) {
      restartStream();
    }
  });

  el.settingsScrollSpeed.addEventListener('change', () => {
    settings.scrollSpeed = el.settingsScrollSpeed.value;
    saveSettings();
    toast('Scroll speed: ' + el.settingsScrollSpeed.options[el.settingsScrollSpeed.selectedIndex].text, 'ok');
  });

  el.settingsVibration.addEventListener('click', () => {
    settings.vibration = !settings.vibration;
    el.settingsVibration.setAttribute('aria-checked', settings.vibration ? 'true' : 'false');
    saveSettings();
    if (settings.vibration) {
      vibrate(8); // immediate feedback that it is back on
    }
  });

  el.settingsWake.addEventListener('click', () => {
    settings.wakeLock = !settings.wakeLock;
    el.settingsWake.setAttribute('aria-checked', settings.wakeLock ? 'true' : 'false');
    saveSettings();
    updateWakeLock();
  });

  el.settingsAutoKeyboard.addEventListener('click', () => {
    settings.autoKeyboard = !settings.autoKeyboard;
    el.settingsAutoKeyboard.setAttribute('aria-checked', settings.autoKeyboard ? 'true' : 'false');
    saveSettings();
  });

  el.settingsCopy.addEventListener('click', copyAccessLink);
  el.settingsForget.addEventListener('click', forgetTokenWithConfirm);

  // Destructive: same two-tap confirmation pattern as the Power buttons.
  el.settingsReset.addEventListener('click', () => {
    if (el.settingsReset.dataset.waiting !== 'yes') {
      requestConfirmation(el.settingsReset);
      return;
    }
    cancelConfirmation(el.settingsReset);
    resetSettings();
  });

  renderSettingsLink();
}

/**
 * Restores every setting to its default, re-applies the controls and reopens
 * the mirror stream when the width/quality changed.
 */
function resetSettings() {
  Object.assign(settings, SETTINGS_DEFAULTS);
  saveSettings();
  applySettingsToControls();
  mirror.width = effectiveMirrorWidth();
  mirror.quality = settings.mirrorQuality;
  if (mirror.active) {
    restartStream();
  }
  updateWakeLock();
  toast('Settings reset', 'ok');
}

/* Keeps the screen awake only where it makes sense (Remote/Mirror, visible).
   Unsupported browsers (iOS) simply do nothing. */
async function updateWakeLock() {
  const wanted = settings.wakeLock &&
    (tab === 'screen' || tab === 'mirror') &&
    document.visibilityState === 'visible';
  if (wanted) {
    if (wakeLock || !navigator.wakeLock) {
      return;
    }
    try {
      wakeLock = await navigator.wakeLock.request('screen');
      wakeLock.addEventListener('release', () => {
        wakeLock = null;
      });
    } catch (error) {
      wakeLock = null; // permission denied or unsupported: degrade silently
    }
  } else if (wakeLock) {
    try {
      await wakeLock.release();
    } catch (error) {
      // Already released.
    }
    wakeLock = null;
  }
}

/* ---------- Tabs ---------- */

/**
 * Switches the visible tab: updates ARIA/active state, relocates the shared
 * keyboard button, starts/stops the mirror stream, and refreshes the Updates
 * card the first time Settings opens.
 * @param {string} name - tab id: "power" | "screen" | "mirror" | "apps" | "settings".
 */
function setTab(name) {
  if (!name) {
    return;
  }
  tab = name;
  el.app.dataset.tab = name;
  // One #keyboard-toggle for both tabs: it lives in the Remote shell as a
  // normal pill and only floats (fixed) while the Mirror tab is active.
  if (name === 'mirror') {
    el.app.appendChild(el.keyboardToggle);
  } else if (el.keyboardToggle.parentElement !== el.remoteFooter) {
    el.remoteFooter.appendChild(el.keyboardToggle);
  }
  el.tabs.forEach((button) => {
    const active = button.dataset.tab === name;
    button.classList.toggle('active', active);
    button.setAttribute('aria-selected', active ? 'true' : 'false');
    button.tabIndex = active ? 0 : -1;
  });
  el.views.forEach((view) => {
    view.hidden = view.id !== 'view-' + name;
  });
  if (name !== 'screen') {
    // Leaving Remote: no point in keeping the cursor moving.
    stopTrackpad();
    stopScrollBar();
    disableAirMode();
  }
  // Leaving the Mirror tab must never leave a stuck fullscreen state behind.
  if (name !== 'mirror' && isMirrorFullscreen()) {
    exitMirrorFullscreen();
  }
  // The mirror loop only runs while its tab is visible.
  closeKeyboard();
  if (name === 'mirror') {
    // Auto width follows the current phone screen, even after a rotation
    // while another tab was visible.
    if (settings.mirrorWidth === 'auto') {
      mirror.width = effectiveMirrorWidth();
    }
    startStream();
  } else {
    stopStream();
  }
  updateWakeLock();
  // First time Settings is opened: refresh the Updates card with the cached
  // (cheap) endpoint result, no GitHub round-trip.
  if (name === 'settings' && !updateCardOpened) {
    updateCardOpened = true;
    refreshUpdates(false, true);
  }
  window.scrollTo({ top: 0 });
}

function onTabKeydown(event) {
  const keys = ['ArrowLeft', 'ArrowRight', 'Home', 'End'];
  if (keys.indexOf(event.key) === -1) {
    return;
  }
  event.preventDefault();
  const index = el.tabs.indexOf(event.currentTarget);
  let target = index;
  if (event.key === 'ArrowRight') {
    target = (index + 1) % el.tabs.length;
  } else if (event.key === 'ArrowLeft') {
    target = (index - 1 + el.tabs.length) % el.tabs.length;
  } else if (event.key === 'Home') {
    target = 0;
  } else if (event.key === 'End') {
    target = el.tabs.length - 1;
  }
  const button = el.tabs[target];
  setTab(button.dataset.tab);
  button.focus();
}

/* ---------- Browser tab visibility ---------- */

function onVisibilityChange() {
  if (!token) {
    return;
  }
  if (document.visibilityState === 'visible') {
    // Back in sight: poll the status at once and reopen the mirror loop.
    startTimers();
    refreshStatus(true);
    if (tab === 'mirror') {
      startStream();
    }
    updateWakeLock();
  } else {
    // No browser tab in sight: no frames to request, no pad to keep and no
    // /api/status polling (the interval is stopped, not just skipped).
    stopTimers();
    stopStream();
    stopTrackpad();
    updateWakeLock();
    // Hiding the page drops the real fullscreen; the fallback class must go too.
    if (isMirrorFullscreen()) {
      exitMirrorFullscreen();
    }
  }
}

/* ---------- QR card "Connect from your phone" ---------- */

/* The card only makes sense on the PC itself: the phone is already inside. */
function isLocalHost() {
  const name = window.location.hostname;
  return name === 'localhost' || name === '127.0.0.1' || name === '::1' || name === '[::1]';
}

/* QR link: LAN IP (from the status) and current port, with the token.
   Returns "" if a usable LAN IP is not known yet (it is retried later). */
function phoneLink() {
  const network = status && status.network ? status.network : {};
  const host = network.ip || (isLocalHost() ? '' : window.location.hostname);
  if (!host) {
    return '';
  }
  const port = window.location.port ? ':' + window.location.port : '';
  const protocol = window.location.protocol === 'https:' ? 'https:' : 'http:';
  return protocol + '//' + host + port + '/?t=' + encodeURIComponent(token);
}

function initQrCard() {
  if (!isLocalHost()) {
    el.qrCard.hidden = true;
    el.tokenQrCard.hidden = true;
    return;
  }
  if (el.qrCopy) {
    el.qrCopy.addEventListener('click', () => copyQrLink(el.qrLink));
  }
  if (el.tokenQrCopy) {
    el.tokenQrCopy.addEventListener('click', () => copyQrLink(el.tokenQrLink));
  }
  if (el.qrHide) {
    el.qrHide.addEventListener('click', hideQrCard);
  }
  if (el.tokenQrHide) {
    el.tokenQrHide.addEventListener('click', hideQrCard);
  }
}

/* Hides the QR card until the page is reloaded. */
function hideQrCard() {
  qrHidden = true;
  if (el.qrCard) {
    el.qrCard.hidden = true;
  }
  if (el.tokenQrCard) {
    el.tokenQrCard.hidden = true;
  }
}

/* Requests the SVG from /api/qr and paints it with an object URL (it carries X-Token).
   If the endpoint does not exist or fails, the card stays hidden. */
async function loadQrCard() {
  if (qrHidden) {
    if (el.qrCard) {
      el.qrCard.hidden = true;
    }
    if (el.tokenQrCard) {
      el.tokenQrCard.hidden = true;
    }
    return;
  }
  if (!el.qrCard || !isLocalHost() || !token) {
    if (el.qrCard) {
      el.qrCard.hidden = true;
    }
    if (el.tokenQrCard) {
      el.tokenQrCard.hidden = true;
    }
    return;
  }

  const link = phoneLink();
  if (!link) {
    return; // no LAN IP yet; the next status will retry
  }
  if (link === qrSignature) {
    return; // already loaded with this link
  }
  // If the endpoint does not exist yet, do not retry on every status poll.
  if (Date.now() - lastQrAttempt < 15000) {
    return;
  }
  lastQrAttempt = Date.now();

  try {
    const response = await fetch('/api/qr', {
      headers: { 'X-Token': token },
      cache: 'no-store'
    });
    if (!response.ok) {
      throw new Error('no QR');
    }
    const type = response.headers.get('Content-Type') || '';
    if (type.indexOf('svg') === -1) {
      throw new Error('unexpected format');
    }
    const svg = await response.blob();
    const url = URL.createObjectURL(svg);
    if (el.qrImage) {
      el.qrImage.src = url;
    }
    if (el.tokenQrImage) {
      el.tokenQrImage.src = url;
    }
    renderQrLink(el.qrLink, link);
    renderQrLink(el.tokenQrLink, link);
    el.qrCard.hidden = false;
    if (el.tokenQrCard) {
      el.tokenQrCard.hidden = false;
    }
    qrSignature = link;
  } catch (error) {
    qrSignature = '';
    el.qrCard.hidden = true;
    if (el.tokenQrCard) {
      el.tokenQrCard.hidden = true;
    }
  }
}

/* The token is neither painted nor stored in the DOM: only a masked version is
   shown and the full link is rebuilt when copying (the token already lives in
   memory for the requests). */
function renderQrLink(node, link) {
  if (!node) {
    return;
  }
  node.textContent = link.replace(/\?t=.*$/, '?t=••••');
}

async function copyQrLink(node) {
  if (!node) {
    return;
  }
  const link = phoneLink();
  if (!link) {
    toast('The PC address on the network is not known yet.', 'warning');
    return;
  }
  try {
    await navigator.clipboard.writeText(link);
    toast('Link copied to the clipboard.', 'ok');
  } catch (error) {
    // No clipboard permission: offer the link so it can be copied by hand.
    window.prompt('Copy this link on your phone:', link);
  }
}

/* ---------- Floating notifications ---------- */

function toast(text, type) {
  el.toast.textContent = text;
  el.toast.dataset.type = type || 'ok';
  el.toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.toast.hidden = true;
  }, 3500);
}

/* Start when the DOM is ready. */
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}
