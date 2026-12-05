// This browser module runs the shared loading spinner and request hooks.
// templates/base.html loads it and exposes its controls as JayalaxmiSpinner.
// If you remember one thing: concurrent requests share one balanced spinner.
// The SVG is built per instance so its internal element IDs stay unique.
(function (global) {
  'use strict';

  // Timing and progress limits used by the animation state machine.
  var TIMELINE_MS = 2100;
  var DEFAULT_TYPICAL_MS = 300;
  var HIST_MAX_SAMPLES = 5;
  var MIN_CYCLE1_MS = 600;
  var MAX_CYCLE1_MS = 2400;
  var REPEAT_CYCLE_MS = 2400;
  var CYCLE_HOLD_MS = 250;
  var CYCLE_FADE_MS = 250;
  var CHAIN_WINDOW_MS = 80;
  var CAP_PROGRESS = 0.92;
  var GLOW_THRESHOLD = 0.915;
  var MAX_FRAME_DT_MS = 100;
  var HIST_PREFIX = 'jl_spinner_hist_v1:';
  var NAV_PENDING_KEY = 'jl_spinner_nav_pending_v1';
  var SILK_EASE = 'cubic-bezier(0.22, 1, 0.36, 1)';

  var instanceCounter = 0;

  // Keep a number inside the inclusive range supplied by the caller.
  function clamp(val, min, max) {
    return Math.min(max, Math.max(min, val));
  }

  // Avoid showing a second loader while the first-visit intro is active.
  function isIntroActive() {
    if (typeof document === 'undefined') return false;
    return (
      document.documentElement.classList.contains('intro-active') ||
      document.getElementById('introOverlay') !== null
    );
  }

  // Check the browser preference before starting motion effects.
  function prefersReducedMotion() {
    return (
      typeof window !== 'undefined' &&
      window.matchMedia &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    );
  }

  // Estimate a request duration from recent session samples, using a safe fallback.
  function readEstimate(key) {
    try {
      var raw = window.sessionStorage.getItem(HIST_PREFIX + (key || 'default'));
      if (!raw) return DEFAULT_TYPICAL_MS;
      var arr = JSON.parse(raw);
      if (!Array.isArray(arr) || arr.length === 0) return DEFAULT_TYPICAL_MS;
      // Use the median so one unusually slow request does not dominate the estimate.
      var sorted = arr.slice().sort(function (a, b) { return a - b; });
      var mid = Math.floor(sorted.length / 2);
      var med = sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
      return isFinite(med) ? clamp(med, 50, 10000) : DEFAULT_TYPICAL_MS;
    } catch (e) {
      return DEFAULT_TYPICAL_MS;
    }
  }

  // Save a bounded set of recent request durations for later spinner timing.
  function recordEstimate(key, durationMs) {
    if (!isFinite(durationMs) || durationMs <= 0) return;
    try {
      var storageKey = HIST_PREFIX + (key || 'default');
      var raw = window.sessionStorage.getItem(storageKey);
      var arr = raw ? JSON.parse(raw) : [];
      if (!Array.isArray(arr)) arr = [];
      arr.push(Math.round(clamp(durationMs, 1, 30000)));
      if (arr.length > HIST_MAX_SAMPLES) {
        arr = arr.slice(arr.length - HIST_MAX_SAMPLES);
      }
      window.sessionStorage.setItem(storageKey, JSON.stringify(arr));
    } catch (e) {
      // sessionStorage unavailable
    }
  }

  // Build one emblem as SVG markup; uid prevents ID collisions between instances.
  function buildEmblemSvg(uid) {
    // 1. Prefix every definition ID with this spinner's unique instance ID.
    var satinId = uid + 'satinGold';
    var petalId = uid + 'petalGold';
    var sparkId = uid + 'sparkGrad';
    var topId = uid + 'scrollTopHalf';
    var botId = uid + 'scrollBottomHalf';
    var pVert = uid + 'petalVert';
    var pInner = uid + 'petalInner';
    var pOuterMed = uid + 'petalOuterMed';
    var pSlender = uid + 'petalSlender';
    var pMainHoriz = uid + 'petalMainHoriz';

    // 2. Return both mirrored flowers with delays for each ring of petals.
    function petalGroup(delayMs) {
      return (
        '<g transform="rotate(-140)"><use href="#' + pInner + '" class="jl-petal" data-delay="' + delayMs[0] + '" /></g>' +
        '<g transform="rotate(140)"><use href="#' + pInner + '" class="jl-petal" data-delay="' + delayMs[0] + '" /></g>' +
        '<g transform="rotate(-90)"><use href="#' + pVert + '" class="jl-petal" data-delay="' + delayMs[1] + '" /></g>' +
        '<g transform="rotate(90)"><use href="#' + pVert + '" class="jl-petal" data-delay="' + delayMs[1] + '" /></g>' +
        '<g transform="rotate(-48)"><use href="#' + pOuterMed + '" class="jl-petal" data-delay="' + delayMs[2] + '" /></g>' +
        '<g transform="rotate(48)"><use href="#' + pOuterMed + '" class="jl-petal" data-delay="' + delayMs[2] + '" /></g>' +
        '<g transform="rotate(-22)"><use href="#' + pSlender + '" class="jl-petal" data-delay="' + delayMs[3] + '" /></g>' +
        '<g transform="rotate(22)"><use href="#' + pSlender + '" class="jl-petal" data-delay="' + delayMs[3] + '" /></g>' +
        '<g transform="rotate(0)"><use href="#' + pMainHoriz + '" class="jl-petal" data-delay="' + delayMs[4] + '" /></g>'
      );
    }

    var delays = [1000, 1100, 1200, 1300, 1400];

    // 3. Assemble the gradients, center, scrolls, and matching floral groups.
    return (
      '<svg id="' + uid + 'jayalaxmiEmblem" viewBox="0 0 300 130" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">' +
        '<defs>' +
          '<linearGradient id="' + satinId + '" x1="0%" y1="0%" x2="100%" y2="100%">' +
            '<stop offset="0%" stop-color="#F8D98E" />' +
            '<stop offset="45%" stop-color="#F2BE5A" />' +
            '<stop offset="100%" stop-color="#E9B04A" />' +
          '</linearGradient>' +
          '<linearGradient id="' + petalId + '" x1="0%" y1="50%" x2="100%" y2="50%">' +
            '<stop offset="0%" stop-color="#E9B04A" />' +
            '<stop offset="55%" stop-color="#F2BE5A" />' +
            '<stop offset="100%" stop-color="#F8D98E" />' +
          '</linearGradient>' +
          '<radialGradient id="' + sparkId + '" cx="50%" cy="50%" r="50%">' +
            '<stop offset="0%" stop-color="#FFF7D6" stop-opacity="0.92" />' +
            '<stop offset="50%" stop-color="#F2BE5A" stop-opacity="0.4" />' +
            '<stop offset="100%" stop-color="#E9B04A" stop-opacity="0" />' +
          '</radialGradient>' +
          '<path id="' + topId + '" d="M 162 65 C 162 42, 160 22, 174 18 C 186 15, 206 16, 211 21 C 214 24, 211 29, 206 28 C 203 27.5, 203 24, 205.5 23.5" />' +
          '<path id="' + botId + '" d="M 162 65 C 162 88, 160 108, 174 112 C 186 115, 206 114, 211 109 C 214 106, 211 101, 206 102 C 203 102.5, 203 106, 205.5 106.5" />' +
          '<path id="' + pVert + '" d="M 5 0 C 12 -5.5, 29 -8.8, 36.5 -4.2 C 39.5 -2.2, 39.5 2.2, 36.5 4.2 C 29 8.8, 12 5.5, 5 0 Z" />' +
          '<path id="' + pInner + '" d="M 5 0 C 9.5 -3.6, 17.5 -5.4, 22 -2.4 C 23.8 -1.2, 23.8 1.2, 22 2.4 C 17.5 5.4, 9.5 3.6, 5 0 Z" />' +
          '<path id="' + pOuterMed + '" d="M 5 0 C 11 -4.4, 23 -6.8, 29 -3.1 C 31.4 -1.6, 31.4 1.6, 29 3.1 C 23 6.8, 11 4.4, 5 0 Z" />' +
          '<path id="' + pSlender + '" d="M 5.5 0 C 14 -3.1, 29 -4.5, 38 -1.8 C 40.2 -1.0, 40.2 1.0, 38 1.8 C 29 4.5, 14 3.1, 5.5 0 Z" />' +
          '<path id="' + pMainHoriz + '" d="M 5.5 0 C 16 -5.2, 42 -8.2, 53 -3.8 C 56.8 -2.1, 56.8 2.1, 53 3.8 C 42 8.2, 16 5.2, 5.5 0 Z" />' +
        '</defs>' +
        '<circle class="jl-aura" cx="150" cy="65" r="54" fill="url(#' + sparkId + ')" />' +
        '<circle class="jl-spark" cx="150" cy="65" r="12" fill="url(#' + sparkId + ')" />' +
        '<circle class="jl-dot" cx="150" cy="65" r="4.2" fill="url(#' + satinId + ')" />' +
        '<g fill="none" stroke="url(#' + satinId + ')" stroke-width="4.8" stroke-linecap="round" stroke-linejoin="round">' +
          '<use href="#' + topId + '" class="jl-stroke" data-half="top" />' +
          '<use href="#' + botId + '" class="jl-stroke" data-half="bot" />' +
          '<g transform="translate(300, 0) scale(-1, 1)">' +
            '<use href="#' + topId + '" class="jl-stroke" data-half="top" />' +
            '<use href="#' + botId + '" class="jl-stroke" data-half="bot" />' +
          '</g>' +
        '</g>' +
        '<g transform="translate(192, 65)" fill="url(#' + petalId + ')">' + petalGroup(delays) + '</g>' +
        '<g transform="translate(300, 0) scale(-1, 1)">' +
          '<g transform="translate(192, 65)" fill="url(#' + petalId + ')">' + petalGroup(delays) + '</g>' +
        '</g>' +
      '</svg>'
    );
  }

  // Create a spinner controller and its private timer, animation, and DOM state.
  // Options choose size, label, overlay, container, timing, and request key.
  // The returned methods control loading; start and destroy can change the DOM.
  function createSpinnerInstance(options) {
    options = options || {};
    // 1. Resolve defaults once, then keep the active overlay state per instance.
    var size = options.size !== undefined ? options.size : 140;
    var defaultOverlay = options.overlay || 'none';
    var defaultScrim = Boolean(options.scrim);
    var label = options.label || 'Loading';
    var explicitShowDelay = options.showDelayMs !== undefined ? options.showDelayMs : null;
    var defaultContainer = options.container || null;
    var key = options.key || 'default';

    var activeOverlay = defaultOverlay;
    var activeContainer = defaultContainer;
    var activeScrim = defaultScrim;

    var uid = 'jl-' + (++instanceCounter) + '-';
    var host = null;
    var spinnerEl = null;
    var animations = [];
    var timers = [];
    var rafId = null;

    var activeCount = 0;
    var phase = 'idle'; // idle | waiting | loading | cycle-hold | cycle-fade | completing | final-hold | final-fade | final-fade-emblem
    var p = 0;
    var determinateProgress = null;
    var loadStartTs = 0;
    var lastDoneTs = 0;
    var lastFrameTs = 0;
    var phaseElapsedMs = 0;
    var cycleCount = 0;
    var cycleDurationMs = MIN_CYCLE1_MS;
    var emblemOpacity = 1;
    var tweenStartP = 0;
    var tweenDurationMs = 120;
    var wrapHoldMs = 20;
    var wrapFadeMs = 80;
    var expectedMs = DEFAULT_TYPICAL_MS;
    var showDelayMs = explicitShowDelay !== null ? explicitShowDelay : clamp(1.25 * DEFAULT_TYPICAL_MS, 150, 500);
    var reduced = false;
    var mounted = false;
    var destroyed = false;

    // Track a timer so it can be cancelled when the request ends or resets.
    function addTimer(fn, ms) {
      var id = setTimeout(fn, ms);
      timers.push(id);
      return id;
    }

    // Cancel every timer owned by this spinner instance.
    function clearTimers() {
      for (var i = 0; i < timers.length; i++) {
        clearTimeout(timers[i]);
      }
      timers = [];
    }

    // Stop the current animation frame loop, if one is scheduled.
    function stopRaf() {
      if (rafId !== null) {
        cancelAnimationFrame(rafId);
        rafId = null;
      }
    }

    // Cancel Web Animations before removing or rebuilding the spinner.
    function cancelAnimations() {
      for (var i = 0; i < animations.length; i++) {
        try {
          animations[i].cancel();
        } catch (e) {}
      }
      animations = [];
    }

    // Mark main content busy only when the spinner covers the whole page.
    function setMainBusy(busy) {
      if (activeOverlay !== 'page') return;
      var main = document.querySelector('main');
      if (!main) return;
      if (busy) {
        main.setAttribute('aria-busy', 'true');
      } else {
        main.removeAttribute('aria-busy');
      }
    }

    // Set the spinner's CSS size value from a number or CSS string.
    function applySize(el) {
      var sizeVal = typeof size === 'number' ? size + 'px' : String(size);
      el.style.setProperty('--jl-size', sizeVal);
    }

    // Prepare paused Web Animations, or use the static emblem when needed.
    function setupAnimations() {
      if (!spinnerEl) return;
      reduced = prefersReducedMotion();
      if (reduced || typeof spinnerEl.animate !== 'function') {
        spinnerEl.classList.add('jl-static');
        return;
      }

      var topDef = spinnerEl.querySelector('#' + uid + 'scrollTopHalf');
      var botDef = spinnerEl.querySelector('#' + uid + 'scrollBottomHalf');
      var strokes = spinnerEl.querySelectorAll('.jl-stroke');
      var dot = spinnerEl.querySelector('.jl-dot');
      var spark = spinnerEl.querySelector('.jl-spark');
      var aura = spinnerEl.querySelector('.jl-aura');
      var petals = spinnerEl.querySelectorAll('.jl-petal');

      if (!topDef || !botDef) return;

      var topLen = topDef.getTotalLength();
      var botLen = botDef.getTotalLength();

      // Register each animation paused so syncProgress can seek to one timeline.
      function registerAnim(el, keyframes, timing) {
        if (!el) return;
        var anim = el.animate(keyframes, timing);
        anim.pause();
        animations.push(anim);
      }

      // Reveal the center before drawing the emblem's scrolls and petals.
      if (dot) {
        registerAnim(
          dot,
          [
            { offset: 0, opacity: 0, transform: 'scale(0.2)' },
            { offset: 0.62, opacity: 1, transform: 'scale(1.2)' },
            { offset: 1, opacity: 1, transform: 'scale(1)' }
          ],
          { delay: 40, duration: 520, easing: SILK_EASE, fill: 'both' }
        );
      }

      if (spark) {
        registerAnim(
          spark,
          [
            { offset: 0, opacity: 0, transform: 'scale(0.3)' },
            { offset: 0.35, opacity: 0.7, transform: 'scale(2.1)' },
            { offset: 1, opacity: 0, transform: 'scale(3.4)' }
          ],
          { delay: 40, duration: 750, easing: 'ease-out', fill: 'both' }
        );
      }

      // Draw both scroll halves from their measured path lengths.
      strokes.forEach(function (el) {
        var len = el.getAttribute('data-half') === 'top' ? topLen : botLen;
        el.style.strokeDasharray = String(len);
        el.style.strokeDashoffset = String(len);
        registerAnim(
          el,
          [{ strokeDashoffset: len }, { strokeDashoffset: 0 }],
          { delay: 140, duration: 950, easing: SILK_EASE, fill: 'both' }
        );
        registerAnim(
          el,
          [{ opacity: 0 }, { opacity: 1 }],
          { delay: 140, duration: 180, easing: 'ease', fill: 'both' }
        );
      });

      // Bloom each petal after its configured delay.
      petals.forEach(function (el) {
        var d = parseFloat(el.getAttribute('data-delay') || '1000');
        registerAnim(
          el,
          [
            { offset: 0, opacity: 0, transform: 'scale(0)' },
            { offset: 0.68, opacity: 1, transform: 'scale(1.06)' },
            { offset: 1, opacity: 1, transform: 'scale(1)' }
          ],
          { delay: d, duration: 620, easing: SILK_EASE, fill: 'both' }
        );
      });

      if (aura) {
        registerAnim(
          aura,
          [
            { offset: 0, opacity: 0, transform: 'scale(0.75)' },
            { offset: 0.45, opacity: 0.35, transform: 'scale(1.08)' },
            { offset: 1, opacity: 0, transform: 'scale(1.22)' }
          ],
          { delay: 1200, duration: 900, easing: 'ease-out', fill: 'both' }
        );
      }

      syncProgress(p);
    }

    // Seek all animations to the same point on the spinner timeline.
    function syncProgress(progressVal) {
      var clamped = clamp(progressVal, 0, 1);
      var timeMs = clamped * TIMELINE_MS;
      for (var i = 0; i < animations.length; i++) {
        try {
          animations[i].currentTime = timeMs;
        } catch (e) {}
      }
      if (spinnerEl) {
        if (!reduced && clamped >= GLOW_THRESHOLD) {
          spinnerEl.classList.add('jl-glow');
        } else {
          spinnerEl.classList.remove('jl-glow');
        }
      }
    }

    // Add the spinner to its target, label it for assistive technology, and animate it.
    function mount() {
      if (mounted || destroyed) return;
      mounted = true;

      // 2. Create the accessible host and generate this instance's SVG.
      host = document.createElement('div');
      host.className = 'jl-spinner-host jl-overlay-' + activeOverlay + (activeScrim ? ' jl-scrim' : '') + ' jl-entering';
      host.setAttribute('role', 'status');
      host.setAttribute('aria-label', label);
      applySize(host);

      spinnerEl = document.createElement('div');
      spinnerEl.className = 'jl-spinner';
      spinnerEl.innerHTML = buildEmblemSvg(uid);
      host.appendChild(spinnerEl);

      var parent = (activeOverlay === 'area' && activeContainer) ? activeContainer : document.body;
      if (activeOverlay === 'area' && parent && parent !== document.body) {
        var cs = window.getComputedStyle(parent);
        if (cs.position === 'static') {
          parent.style.position = 'relative';
        }
      }
      parent.appendChild(host);
      setMainBusy(true);

      // 3. Prepare the animation and remove the entrance state on the next frame.
      setupAnimations();

      if (host.classList.contains('jl-entering')) {
        // Let the browser render the initial state before revealing the spinner.
        requestAnimationFrame(function () {
          if (host) host.classList.remove('jl-entering');
        });
      }
    }

    // Remove the spinner and restore all per-request state to its defaults.
    function unmount() {
      stopRaf();
      clearTimers();
      cancelAnimations();
      setMainBusy(false);
      if (host && host.parentNode) {
        host.parentNode.removeChild(host);
      }
      host = null;
      spinnerEl = null;
      mounted = false;
      phase = 'idle';
      p = 0;
      phaseElapsedMs = 0;
      cycleCount = 0;
      emblemOpacity = 1;
      determinateProgress = null;
      activeOverlay = defaultOverlay;
      activeContainer = defaultContainer;
      activeScrim = defaultScrim;
    }

    // Cancel active work and return the instance to its idle state.
    function reset() {
      activeCount = 0;
      unmount();
    }

    // Start the final fade and keep the frame loop alive until it completes.
    function beginFinalFade() {
      phase = 'final-fade';
      phaseElapsedMs = 0;
      if (host) {
        host.style.pointerEvents = 'none';
        host.style.transition = 'opacity ' + Math.round(wrapFadeMs) + 'ms ease';
        host.setAttribute('aria-hidden', 'true');
        host.removeAttribute('role');
        host.classList.add('jl-fade');
      }
      ensureRaf();
    }

    // Reconstruct a phase snapshot when a delayed spinner first becomes visible.
    function computeStateAtElapsed(elapsedMs) {
      if (elapsedMs < cycleDurationMs) {
        return {
          phase: 'loading',
          p: clamp(elapsedMs / cycleDurationMs, 0, 1),
          phaseElapsedMs: elapsedMs,
          cycleCount: 0,
          cycleDurationMs: cycleDurationMs,
          emblemOpacity: 1
        };
      }
      var rem = elapsedMs - cycleDurationMs;
      var cCount = 0;
      while (true) {
        if (rem < CYCLE_HOLD_MS) {
          return { phase: 'cycle-hold', p: 1, phaseElapsedMs: rem, cycleCount: cCount, cycleDurationMs: cCount === 0 ? cycleDurationMs : REPEAT_CYCLE_MS, emblemOpacity: 1 };
        }
        rem -= CYCLE_HOLD_MS;
        if (rem < CYCLE_FADE_MS) {
          return { phase: 'cycle-fade', p: 1, phaseElapsedMs: rem, cycleCount: cCount, cycleDurationMs: cCount === 0 ? cycleDurationMs : REPEAT_CYCLE_MS, emblemOpacity: 1 - clamp(rem / CYCLE_FADE_MS, 0, 1) };
        }
        rem -= CYCLE_FADE_MS;
        cCount += 1;
        if (rem < REPEAT_CYCLE_MS) {
          return { phase: 'loading', p: clamp(rem / REPEAT_CYCLE_MS, 0, 1), phaseElapsedMs: rem, cycleCount: cCount, cycleDurationMs: REPEAT_CYCLE_MS, emblemOpacity: 1 };
        }
        rem -= REPEAT_CYCLE_MS;
      }
    }

    // Advance one animation frame through loading, wrapping, and completion phases.
    // Input: frame time. Side effects: updates progress, opacity, and DOM state.
    function tick(now) {
      rafId = null;
      // 1. Pause while hidden or destroyed; the visibility handler restarts the loop.
      if (destroyed || document.hidden) {
        return;
      }

      // 2. Limit large frame gaps so returning from a background tab cannot jump ahead.
      var rawDt = lastFrameTs ? Math.max(0, now - lastFrameTs) : 16;
      var dt = Math.min(MAX_FRAME_DT_MS, rawDt);
      lastFrameTs = now;
      phaseElapsedMs += dt;

      // 3. Update the current phase, then request another frame when work remains.
      if (phase === 'loading') {
        if (reduced) {
          return;
        }
        if (determinateProgress !== null) {
          var targetDet = Math.min(CAP_PROGRESS, clamp(determinateProgress, 0, 1));
          if (targetDet > p) {
            p = Math.max(p, p + (targetDet - p) * Math.min(1, dt / 120));
          }
          syncProgress(p);
        } else {
          p = clamp(phaseElapsedMs / cycleDurationMs, 0, 1);
          syncProgress(p);
          if (p >= 1) {
            p = 1;
            phase = 'cycle-hold';
            phaseElapsedMs = 0;
          }
        }
        rafId = requestAnimationFrame(tick);
      } else if (phase === 'cycle-hold') {
        if (phaseElapsedMs >= CYCLE_HOLD_MS) {
          phase = 'cycle-fade';
          phaseElapsedMs = 0;
        }
        rafId = requestAnimationFrame(tick);
      } else if (phase === 'cycle-fade') {
        emblemOpacity = 1 - clamp(phaseElapsedMs / CYCLE_FADE_MS, 0, 1);
        if (spinnerEl) spinnerEl.style.opacity = String(emblemOpacity);
        if (phaseElapsedMs >= CYCLE_FADE_MS) {
          cycleCount += 1;
          p = 0;
          emblemOpacity = 1;
          if (spinnerEl) {
            spinnerEl.style.opacity = '1';
            spinnerEl.classList.remove('jl-glow');
          }
          syncProgress(0);
          cycleDurationMs = REPEAT_CYCLE_MS;
          phase = 'loading';
          phaseElapsedMs = 0;
        }
        rafId = requestAnimationFrame(tick);
      } else if (phase === 'completing') {
        var tNorm = clamp(phaseElapsedMs / tweenDurationMs, 0, 1);
        var eased = 1 - Math.pow(1 - tNorm, 2);
        p = Math.max(p, tweenStartP + (1 - tweenStartP) * eased);
        syncProgress(p);
        if (tNorm >= 1) {
          p = 1;
          phase = 'final-hold';
          phaseElapsedMs = Math.max(0, phaseElapsedMs - tweenDurationMs);
        }
        rafId = requestAnimationFrame(tick);
      } else if (phase === 'final-hold') {
        if (phaseElapsedMs >= wrapHoldMs) {
          var overshoot = Math.max(0, phaseElapsedMs - wrapHoldMs);
          beginFinalFade();
          phaseElapsedMs = overshoot;
        } else {
          rafId = requestAnimationFrame(tick);
        }
      } else if (phase === 'final-fade') {
        if (phaseElapsedMs >= wrapFadeMs) {
          unmount();
        } else {
          rafId = requestAnimationFrame(tick);
        }
      } else if (phase === 'final-fade-emblem') {
        emblemOpacity = 1 - clamp(phaseElapsedMs / wrapFadeMs, 0, 1);
        if (spinnerEl) spinnerEl.style.opacity = String(emblemOpacity);
        if (phaseElapsedMs >= wrapFadeMs) {
          unmount();
        } else {
          rafId = requestAnimationFrame(tick);
        }
      } else {
        rafId = null;
      }
    }

    // Schedule one animation frame only when the page and instance can advance.
    function ensureRaf() {
      if (rafId === null && !document.hidden && !destroyed) {
        lastFrameTs = performance.now();
        rafId = requestAnimationFrame(tick);
      }
    }

    // Begin or join a loading request, choosing the requested overlay and timing.
    // Inputs: optional key and options. Side effects: updates the shared count and DOM.
    function start(overrideKey, startOpts) {
      if (destroyed) return;
      if (isIntroActive()) return;

      if (overrideKey) key = overrideKey;
      startOpts = startOpts || {};

      // 1. Set the overlay for the first request, or promote it to cover the page.
      if (activeCount === 0 && phase === 'idle') {
        activeOverlay = startOpts.overlay || defaultOverlay;
        activeContainer = startOpts.container !== undefined ? startOpts.container : defaultContainer;
        activeScrim = startOpts.scrim !== undefined ? Boolean(startOpts.scrim) : defaultScrim;
      } else if (startOpts.overlay === 'page' && activeOverlay !== 'page') {
        // Escalate area overlay to page overlay if an overlapping page-level request starts
        activeOverlay = 'page';
        activeContainer = null;
        if (mounted && host) {
          host.classList.remove('jl-overlay-area');
          host.classList.add('jl-overlay-page');
          if (host.parentNode !== document.body) {
            document.body.appendChild(host);
          }
          setMainBusy(true);
        }
      }

      // 2. Count overlapping requests; only the first one starts the animation.
      activeCount += 1;

      if (
        phase === 'completing' ||
        phase === 'final-hold' ||
        phase === 'final-fade' ||
        phase === 'final-fade-emblem'
      ) {
        clearTimers();
        if (host) {
          host.style.pointerEvents = '';
          host.style.transition = '';
          host.classList.remove('jl-fade');
          host.removeAttribute('aria-hidden');
          host.setAttribute('role', 'status');
        }
        setMainBusy(true);
        if (phase === 'completing') {
          phase = 'loading';
          phaseElapsedMs = p * cycleDurationMs;
        } else if (phase === 'final-hold' || phase === 'final-fade') {
          phase = 'cycle-hold';
          phaseElapsedMs = 0;
        } else if (phase === 'final-fade-emblem') {
          phase = 'cycle-fade';
        }
        ensureRaf();
        return;
      }

      if (activeCount > 1) return;

      var nowTs = performance.now();
      var isChained = lastDoneTs > 0 && (nowTs - lastDoneTs) <= CHAIN_WINDOW_MS;

      // 3. Use prior durations to time the first cycle and delay showing the loader.
      expectedMs = readEstimate(key);
      showDelayMs = explicitShowDelay !== null ? explicitShowDelay : clamp(1.25 * expectedMs, 150, 500);
      cycleDurationMs = clamp(expectedMs * 1.1, MIN_CYCLE1_MS, MAX_CYCLE1_MS);
      cycleCount = 0;
      if (!isChained) {
        loadStartTs = nowTs;
      }
      phaseElapsedMs = 0;
      emblemOpacity = 1;
      p = 0;
      determinateProgress = null;

      // 4. Mount now when requested, otherwise wait and catch up to elapsed time.
      if (showDelayMs <= 0) {
        var elapsedNow = Math.max(0, nowTs - loadStartTs);
        var syncNow = computeStateAtElapsed(elapsedNow);
        phase = syncNow.phase;
        p = syncNow.p;
        phaseElapsedMs = syncNow.phaseElapsedMs;
        cycleCount = syncNow.cycleCount;
        cycleDurationMs = syncNow.cycleDurationMs;
        emblemOpacity = syncNow.emblemOpacity;
        mount();
        if (spinnerEl && emblemOpacity < 1) spinnerEl.style.opacity = String(emblemOpacity);
        ensureRaf();
      } else {
        phase = 'waiting';
        clearTimers();
        var waitRemaining = isChained ? Math.max(0, showDelayMs - (nowTs - loadStartTs)) : showDelayMs;
        addTimer(function () {
          if (phase !== 'waiting' || activeCount <= 0 || destroyed || isIntroActive()) return;
          var elapsedAtShow = Math.max(0, performance.now() - loadStartTs);
          var syncState = computeStateAtElapsed(elapsedAtShow);
          phase = syncState.phase;
          p = syncState.p;
          phaseElapsedMs = syncState.phaseElapsedMs;
          cycleCount = syncState.cycleCount;
          cycleDurationMs = syncState.cycleDurationMs;
          emblemOpacity = syncState.emblemOpacity;
          mount();
          if (spinnerEl && emblemOpacity < 1) spinnerEl.style.opacity = String(emblemOpacity);
          ensureRaf();
        }, waitRemaining);
      }
    }

    // Complete one loading reference; only the final completion hides the spinner.
    // The observed duration is saved so later requests can use a better estimate.
    function done() {
      if (destroyed) return;
      // 1. Keep the spinner visible until every overlapping request has finished.
      if (activeCount > 0) activeCount -= 1;
      if (activeCount > 0) return;

      // 2. Save this request's duration for future show-delay and cycle estimates.
      var nowTs = performance.now();
      lastDoneTs = nowTs;
      var realL = loadStartTs > 0 ? Math.max(1, nowTs - loadStartTs) : DEFAULT_TYPICAL_MS;
      recordEstimate(key, realL);

      if (phase === 'waiting') {
        clearTimers();
        phase = 'idle';
        p = 0;
        activeOverlay = defaultOverlay;
        activeContainer = defaultContainer;
        activeScrim = defaultScrim;
        return;
      }

      if (host) {
        host.style.pointerEvents = 'none';
      }
      setMainBusy(false);

      // 3. Scale the finish animation to the observed request duration.
      // Wrap-up scaled to real load time L (worst case <= 460ms + <=16ms frame quant <= 480ms)
      var scaledW = clamp(0.25 * realL, 80, 290);
      wrapHoldMs = clamp(0.05 * realL, 0, 40);
      wrapFadeMs = clamp(0.10 * realL, 60, 130);

      if (reduced && (phase === 'loading' || phase === 'cycle-hold' || phase === 'cycle-fade')) {
        phase = 'final-hold';
        phaseElapsedMs = 0;
        ensureRaf();
        return;
      }

      if (phase === 'loading') {
        phase = 'completing';
        tweenStartP = p;
        phaseElapsedMs = 0;
        tweenDurationMs = scaledW;
        ensureRaf();
      } else if (phase === 'cycle-hold') {
        beginFinalFade();
      } else if (phase === 'cycle-fade') {
        phase = 'final-fade-emblem';
        phaseElapsedMs = (1 - emblemOpacity) * wrapFadeMs;
        if (host) {
          host.setAttribute('aria-hidden', 'true');
          host.removeAttribute('role');
        }
        ensureRaf();
      }
    }

    // Set progress from zero to one; null restores indeterminate mode.
    function setProgress(val) {
      if (val === null || val === undefined) {
        determinateProgress = null;
        return;
      }
      var num = Number(val);
      if (isFinite(num)) {
        determinateProgress = clamp(num, 0, 1);
      }
    }

    // Update an instance from an options object with progress or loading state.
    function update(nextOpts) {
      if (!nextOpts) return;
      if (nextOpts.progress !== undefined) setProgress(nextOpts.progress);
      if (nextOpts.loading === true && activeCount === 0) start(nextOpts.key, nextOpts);
      if (nextOpts.loading === false && activeCount > 0) done();
    }

    // Pause frame work while hidden, then resume any phase that is still active.
    function onVisibilityChange() {
      if (destroyed) return;
      if (document.hidden) {
        stopRaf();
      } else {
        lastFrameTs = performance.now();
        if (
          phase === 'loading' ||
          phase === 'cycle-hold' ||
          phase === 'cycle-fade' ||
          phase === 'completing' ||
          phase === 'final-hold' ||
          phase === 'final-fade' ||
          phase === 'final-fade-emblem'
        ) {
          ensureRaf();
        }
      }
    }

    document.addEventListener('visibilitychange', onVisibilityChange);

    // Permanently stop this instance, remove its listener, and clear its DOM.
    function destroy() {
      destroyed = true;
      document.removeEventListener('visibilitychange', onVisibilityChange);
      activeCount = 0;
      unmount();
    }

    if (options.loading) {
      start(key);
    }

    return {
      start: start,
      done: done,
      reset: reset,
      setProgress: setProgress,
      update: update,
      destroy: destroy,
      // Return a read-only snapshot for status and diagnostics.
      getState: function () {
        return {
          phase: phase,
          progress: p,
          cycleCount: cycleCount,
          activeCount: activeCount,
          mounted: mounted,
          expectedMs: expectedMs,
          overlay: activeOverlay
        };
      }
    };
  }

  // Create a spinner constrained to one container instead of the full page.
  // Input: an element or selector and normal spinner options; output: controller.
  function LoadingBoundary(containerOrSelector, options) {
    var container =
      typeof containerOrSelector === 'string'
        ? document.querySelector(containerOrSelector)
        : containerOrSelector;
    var opts = Object.assign({}, options || {}, {
      overlay: 'area',
      container: container
    });
    return createSpinnerInstance(opts);
  }

  // Single global spinner + counter shared by route transitions, forms, fetch, and XHR
  var pageSpinner = createSpinnerInstance({
    overlay: 'page',
    scrim: false,
    label: 'Loading page',
    key: 'route:' + (typeof location !== 'undefined' ? location.pathname : '/')
  });

  // Track the most recent user interaction element so fetch/XHR can honor data-no-spinner & area overrides
  var lastInteractionEl = null;
  var lastInteractionAt = 0;

  // Remember the latest clicked element so request hooks can choose an overlay.
  function recordInteraction(target) {
    if (target && target.nodeType === 1) {
      lastInteractionEl = target;
      lastInteractionAt = Date.now();
    }
  }

  // Return the recent interaction only while it is still relevant to a request.
  function getRecentInteractionEl() {
    if (!lastInteractionEl) return null;
    if (Date.now() - lastInteractionAt > 250) return null;
    return lastInteractionEl;
  }

  // Check whether an element or its parent opts out of automatic loading UI.
  function hasNoSpinnerAttr(el) {
    return Boolean(el && el.closest && el.closest('[data-no-spinner]'));
  }

  // Ignore third-party, static-asset, and background requests when classifying URLs.
  function isBackgroundOrAssetRequest(urlStr) {
    if (!urlStr) return false;
    try {
      var u = new URL(urlStr, window.location.href);
      // Opt out third-party background chat, fonts, and CDN assets
      if (u.origin !== window.location.origin) {
        if (/watson\.appdomain\.cloud$|ibm\.com$|fonts\.googleapis\.com$|fonts\.gstatic\.com$|cdn\.jsdelivr\.net$/i.test(u.hostname)) {
          return true;
        }
      }
      // Opt out static assets (images, fonts, stylesheets, scripts) and background polling/analytics/suggest paths
      if (/\.(png|jpe?g|gif|webp|svg|ico|woff2?|ttf|eot|css|js)(\?.*)?$/i.test(u.pathname)) {
        return true;
      }
      if (/^\/?(favicon\.ico|static\/)/i.test(u.pathname)) {
        return true;
      }
      if (/\/(analytics|telemetry|metrics|ping|poll|heartbeat|suggest|autocomplete|prefetch)\b/i.test(u.pathname)) {
        return true;
      }
      return false;
    } catch (e) {
      return false;
    }
  }

  // Detect the opt-out header across Fetch Headers, pairs, and plain objects.
  function hasNoSpinnerHeader(headers) {
    if (!headers) return false;
    if (typeof headers.get === 'function') {
      return Boolean(headers.get('X-No-Spinner') || headers.get('x-no-spinner'));
    }
    if (Array.isArray(headers)) {
      return headers.some(function (pair) {
        return pair && String(pair[0]).toLowerCase() === 'x-no-spinner';
      });
    }
    if (typeof headers === 'object') {
      return Object.keys(headers).some(function (k) {
        return k.toLowerCase() === 'x-no-spinner';
      });
    }
    return false;
  }

  // Choose page or local-area coverage from the request and triggering element.
  function resolveOverlayOptions(method, triggerEl) {
    var upper = String(method || 'GET').toUpperCase();
    var overrideEl = triggerEl && triggerEl.closest ? triggerEl.closest('[data-spinner]') : null;
    var overrideMode = overrideEl ? overrideEl.getAttribute('data-spinner') : null;

    if (overrideMode === 'area') {
      var areaContainer =
        (triggerEl && triggerEl.closest && triggerEl.closest('[data-spinner-area]')) ||
        overrideEl;
      return { overlay: 'area', container: areaContainer };
    }
    if (overrideMode === 'page') {
      return { overlay: 'page', container: null };
    }

    if (upper !== 'GET') {
      return { overlay: 'page', container: null };
    }

    var areaEl = triggerEl && triggerEl.closest ? triggerEl.closest('[data-spinner-area]') : null;
    if (areaEl) {
      return { overlay: 'area', container: areaEl };
    }
    return { overlay: 'page', container: null };
  }

  // Disable a submit button during a request and return a function to restore it.
  function disablePendingButton(btn) {
    if (!btn || btn.disabled) return null;
    btn.disabled = true;
    btn.setAttribute('data-jl-disabled', '1');
    return function restore() {
      // Remove only the marker added by this helper.
      btn.disabled = false;
      btn.removeAttribute('data-jl-disabled');
    };
  }

  // Re-enable buttons left disabled after a page is restored from browser history.
  function restoreAllDisabledButtons() {
    if (typeof document === 'undefined' || !document.querySelectorAll) return;
    var btns = document.querySelectorAll('[data-jl-disabled="1"]');
    btns.forEach(function (btn) {
      btn.disabled = false;
      btn.removeAttribute('data-jl-disabled');
    });
  }

  // Wrap Fetch and XMLHttpRequest so network work starts and ends the page spinner.
  // Side effects: replaces browser methods once and tracks request completion.
  function installNetworkHooks() {
    // 1. Wrap window.fetch
    // Wrap Fetch unless it was already wrapped by this module.
    if (typeof global.fetch === 'function' && !global.fetch.__jlWrapped) {
      var origFetch = global.fetch;
      // Route each opted-in Fetch request through a balanced spinner start and done.
      var wrappedFetch = function (input, init) {
        init = init || {};
        var urlStr = typeof input === 'string' ? input : (input && input.url) || '';
        var method = (init.method || (input && input.method) || 'GET').toUpperCase();
        var triggerEl = init.trigger || getRecentInteractionEl();

        var optedOut =
          init.spinner === false ||
          hasNoSpinnerHeader(init.headers) ||
          (input && hasNoSpinnerHeader(input.headers)) ||
          hasNoSpinnerAttr(triggerEl) ||
          isBackgroundOrAssetRequest(urlStr);

        if (optedOut) {
          return origFetch.apply(this, arguments);
        }

        var key = init.spinnerKey || 'fetch:' + urlStr.split('?')[0];
        var overlayOpts = resolveOverlayOptions(method, triggerEl);
        var restoreBtn =
          method !== 'GET' && triggerEl && triggerEl.tagName === 'BUTTON'
            ? disablePendingButton(triggerEl)
            : null;

        pageSpinner.start(key, overlayOpts);

        var settled = false;
        // Finish once even if both success/error paths or a sync throw are involved.
        function settle() {
          if (settled) return;
          settled = true;
          try {
            pageSpinner.done();
          } finally {
            if (restoreBtn) restoreBtn();
          }
        }

        try {
          var promise = origFetch.apply(this, arguments);
          if (promise && typeof promise.then === 'function') {
            return promise.then(
              function (res) {
                settle();
                return res;
              },
              function (err) {
                settle();
                throw err;
              }
            );
          }
          settle();
          return promise;
        } catch (syncErr) {
          settle();
          throw syncErr;
        }
      };
      wrappedFetch.__jlWrapped = true;
      global.fetch = wrappedFetch;
    }

    // 2. Wrap XMLHttpRequest
    // Use its loadend event for completion.
    if (typeof global.XMLHttpRequest === 'function' && !global.XMLHttpRequest.prototype.__jlWrapped) {
      var XHRProto = global.XMLHttpRequest.prototype;
      var origOpen = XHRProto.open;
      var origSetHeader = XHRProto.setRequestHeader;
      var origSend = XHRProto.send;

      // Save request details when the XHR is opened.
      XHRProto.open = function (method, url) {
        this.__jlMethod = String(method || 'GET').toUpperCase();
        this.__jlUrl = String(url || '');
        this.__jlNoSpinner = isBackgroundOrAssetRequest(this.__jlUrl);
        return origOpen.apply(this, arguments);
      };

      // Respect the same explicit opt-out header used by Fetch.
      XHRProto.setRequestHeader = function (name, value) {
        if (String(name || '').toLowerCase() === 'x-no-spinner') {
          this.__jlNoSpinner = true;
        }
        return origSetHeader.apply(this, arguments);
      };

      // Start the spinner for visible requests and always settle on completion.
      XHRProto.send = function () {
        if (this.__jlNoSpinner) {
          return origSend.apply(this, arguments);
        }

        var triggerEl = getRecentInteractionEl();
        if (hasNoSpinnerAttr(triggerEl)) {
          return origSend.apply(this, arguments);
        }

        var method = this.__jlMethod || 'GET';
        var urlStr = this.__jlUrl || '';
        var key = 'xhr:' + urlStr.split('?')[0];
        var overlayOpts = resolveOverlayOptions(method, triggerEl);
        var restoreBtn =
          method !== 'GET' && triggerEl && triggerEl.tagName === 'BUTTON'
            ? disablePendingButton(triggerEl)
            : null;

        pageSpinner.start(key, overlayOpts);

        var settled = false;
        // Guard against finishing the same XHR more than once.
        function settle() {
          if (settled) return;
          settled = true;
          try {
            pageSpinner.done();
          } finally {
            if (restoreBtn) restoreBtn();
          }
        }

        if (typeof this.addEventListener === 'function') {
          this.addEventListener('loadend', settle, { once: true });
        }

        try {
          return origSend.apply(this, arguments);
        } catch (err) {
          settle();
          throw err;
        }
      };

      XHRProto.__jlWrapped = true;
    }
  }

  // Add spinner behavior to internal navigation, form submissions, and page restore.
  // Side effects: records interaction handlers and starts the page-level spinner.
  function wirePageNavigation() {
    // 1. Use the previous page's saved start time to improve future route estimates.
    // Record completed navigation duration from previous page if present
    try {
      var rawNav = window.sessionStorage.getItem(NAV_PENDING_KEY);
      if (rawNav) {
        window.sessionStorage.removeItem(NAV_PENDING_KEY);
        var navInfo = JSON.parse(rawNav);
        if (navInfo && navInfo.key && navInfo.startedAt) {
          recordEstimate(navInfo.key, Date.now() - navInfo.startedAt);
        }
      }
    } catch (e) {}

    // Check whether a link should trigger an in-app full-page loading indicator.
    function isInternalNavLink(anchor) {
      if (!anchor || !anchor.href) return false;
      if (anchor.target && anchor.target.toLowerCase() === '_blank') return false;
      if (anchor.hasAttribute('download')) return false;
      if (hasNoSpinnerAttr(anchor)) return false;
      if (anchor.hasAttribute('data-bs-toggle')) return false;
      var hrefAttr = anchor.getAttribute('href') || '';
      if (!hrefAttr || hrefAttr.charAt(0) === '#') return false;
      if (/^(mailto:|tel:|javascript:)/i.test(hrefAttr)) return false;
      try {
        var url = new URL(anchor.href, window.location.href);
        if (url.origin !== window.location.origin) return false;
        if (url.pathname === window.location.pathname && url.search === window.location.search && url.hash) {
          return false;
        }
        return true;
      } catch (e) {
        return false;
      }
    }

    // Start the spinner for a valid form submit and remember its route timing.
    function startFormNavigation(form, submitter) {
      if (!form || form.tagName !== 'FORM') return;
      if (form.target && form.target.toLowerCase() === '_blank') return;
      if (hasNoSpinnerAttr(form) || hasNoSpinnerAttr(submitter)) return;

      var method = (form.getAttribute('method') || 'GET').toUpperCase();
      var action = form.getAttribute('action') || window.location.pathname;
      var routeKey = 'route:' + action.split('?')[0];

      try {
        window.sessionStorage.setItem(
          NAV_PENDING_KEY,
          JSON.stringify({ key: routeKey, startedAt: Date.now() })
        );
      } catch (err) {}

      var overlayOpts = resolveOverlayOptions(method, submitter || form);
      // Full-page form navigation defaults to page overlay unless explicitly overridden with data-spinner="area"
      var explicitOverride =
        (submitter && submitter.closest && submitter.closest('[data-spinner]')) ||
        (form.closest && form.closest('[data-spinner]'));
      if (!explicitOverride) {
        overlayOpts = { overlay: 'page', container: null };
      }

      pageSpinner.start(routeKey, overlayOpts);

      if (method !== 'GET') {
        var btn = submitter || form.querySelector('button[type="submit"], button:not([type]), input[type="submit"]');
        if (btn) {
          // Defer disabling until after browser serializes form submission payload
          setTimeout(function () {
            disablePendingButton(btn);
          }, 0);
        }
      }
    }

    // Track pointer interaction so later Fetch and XHR calls can find their trigger.
    document.addEventListener(
      'pointerdown',
      function (e) {
        recordInteraction(e.target);
      },
      true
    );

    // 2. Intercept ordinary same-site links, but leave modified clicks alone.
    document.addEventListener('click', function (e) {
      recordInteraction(e.target);
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) {
        return;
      }
      var anchor = e.target && e.target.closest ? e.target.closest('a') : null;
      if (!isInternalNavLink(anchor)) return;
      var url = new URL(anchor.href, window.location.href);
      var routeKey = 'route:' + url.pathname;
      try {
        window.sessionStorage.setItem(
          NAV_PENDING_KEY,
          JSON.stringify({ key: routeKey, startedAt: Date.now() })
        );
      } catch (err) {}
      var overlayOpts = resolveOverlayOptions('GET', anchor);
      if (!anchor.closest('[data-spinner="area"]')) {
        overlayOpts = { overlay: 'page', container: null };
      }
      pageSpinner.start(routeKey, overlayOpts);
    });

    // Track valid submits before the browser begins its normal navigation.
    document.addEventListener('submit', function (e) {
      if (e.defaultPrevented) return;
      var form = e.target;
      if (!form || form.tagName !== 'FORM') return;
      if (typeof form.checkValidity === 'function' && !form.checkValidity()) return;
      recordInteraction(e.submitter || form);
      startFormNavigation(form, e.submitter || null);
    });

    // Also cover direct form.submit() calls, which do not emit a submit event.
    // Wrap programmatic form.submit() (e.g., onchange="this.form.submit()") which bypasses submit events
    if (typeof global.HTMLFormElement === 'function' && !global.HTMLFormElement.prototype.__jlWrapped) {
      var origSubmit = global.HTMLFormElement.prototype.submit;
      global.HTMLFormElement.prototype.submit = function () {
        startFormNavigation(this, getRecentInteractionEl());
        return origSubmit.apply(this, arguments);
      };
      global.HTMLFormElement.prototype.__jlWrapped = true;
    }

    // 3. Restore disabled buttons and clear stale spinner state after page history.
    window.addEventListener('pageshow', function (e) {
      restoreAllDisabledButtons();
      if (e && e.persisted) {
        pageSpinner.reset();
        return;
      }
      if (pageSpinner.getState().activeCount > 0 || pageSpinner.getState().mounted) {
        pageSpinner.reset();
      }
    });
  }

  // Call Fetch with optional spinner key and triggering element metadata.
  // Inputs: Fetch arguments and options; output: the original Fetch promise.
  function trackFetch(input, init, opts) {
    opts = opts || {};
    var mergedInit = Object.assign({}, init || {});
    if (opts.key) mergedInit.spinnerKey = opts.key;
    if (opts.trigger) mergedInit.trigger = opts.trigger;
    return global.fetch(input, mergedInit);
  }

  // Install network wrappers before page code starts issuing requests.
  installNetworkHooks();

  // Wait for the DOM only when this script runs before it has finished loading.
  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', wirePageNavigation);
    } else {
      wirePageNavigation();
    }
  }

  // Public API for page-wide and local loading indicators.
  global.JayalaxmiSpinner = {
    create: createSpinnerInstance,
    useLoadingProgress: createSpinnerInstance,
    LoadingBoundary: LoadingBoundary,
    trackFetch: trackFetch,
    // Expose the active request count without returning internal state.
    getCounter: function () {
      return pageSpinner.getState().activeCount;
    },
    get page() {
      return pageSpinner;
    },
    SHOW_DELAY_MS: clamp(1.25 * DEFAULT_TYPICAL_MS, 150, 500)
  };
})(window);
