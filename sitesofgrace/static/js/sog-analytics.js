/*
 * Sites of Grace: Google Analytics 4 loader (self-hosted).
 *
 * Rendered only when core/analytics.py allows it (production, not staff, never
 * Future Saints, accounts or private pages, no Sec-GPC header). This file adds
 * the browser-side checks and loads gtag.js after first paint.
 *
 *  - Global Privacy Control in the browser: nothing loads at all.
 *  - Consent Mode v2: everything denied in the EEA, the UK and Switzerland;
 *    elsewhere analytics_storage granted, ad_* always denied.
 *  - Google signals and ad personalization off.
 *  - page_location and page_referrer are sent without query strings, so a
 *    search term or plan parameters never reach Google.
 *  - Events carry no personal data: no emails, names, free text or user ids.
 * See docs/seo/README.md.
 */
(function () {
  'use strict';

  var cfgEl = document.getElementById('sog-ga-config');
  if (!cfgEl || navigator.globalPrivacyControl) return;
  var cfg;
  try { cfg = JSON.parse(cfgEl.textContent); } catch (err) { return; }
  if (!cfg || !/^G-[A-Z0-9]{4,20}$/.test(cfg.id || '')) return;

  // EEA (EU 27 + Iceland, Liechtenstein, Norway), United Kingdom, Switzerland.
  var STRICT_REGIONS = ['AT', 'BE', 'BG', 'HR', 'CY', 'CZ', 'DK', 'EE', 'FI', 'FR', 'DE', 'GR', 'HU',
    'IE', 'IT', 'LV', 'LT', 'LU', 'MT', 'NL', 'PL', 'PT', 'RO', 'SK', 'SI', 'ES', 'SE',
    'IS', 'LI', 'NO', 'GB', 'CH'];

  window.dataLayer = window.dataLayer || [];
  function gtag() { window.dataLayer.push(arguments); }

  function cleanLocation(href) {
    try { var u = new URL(href, location.href); return u.origin + u.pathname; } catch (err) { return ''; }
  }
  function cleanReferrer(ref) {
    if (!ref) return '';
    try {
      var u = new URL(ref);
      return u.origin === location.origin ? u.origin + u.pathname : u.origin + '/';
    } catch (err) { return ''; }
  }

  gtag('consent', 'default', {
    ad_storage: 'denied', ad_user_data: 'denied', ad_personalization: 'denied',
    analytics_storage: 'denied', region: STRICT_REGIONS
  });
  gtag('consent', 'default', {
    ad_storage: 'denied', ad_user_data: 'denied', ad_personalization: 'denied',
    analytics_storage: 'granted'
  });
  gtag('js', new Date());
  gtag('config', cfg.id, {
    allow_google_signals: false,
    allow_ad_personalization_signals: false,
    page_location: cleanLocation(location.href),
    page_referrer: cleanReferrer(document.referrer)
  });

  function send(name, params) { gtag('event', name, params || {}); }

  function load() {
    var s = document.createElement('script');
    s.async = true;
    s.src = 'https://www.googletagmanager.com/gtag/js?id=' + encodeURIComponent(cfg.id);
    document.head.appendChild(s);
  }
  function afterPaint(fn) {
    var idle = window.requestIdleCallback || function (f) { return setTimeout(f, 1); };
    requestAnimationFrame(function () { idle(fn, { timeout: 3000 }); });
  }
  if (document.readyState === 'complete') afterPaint(load);
  else window.addEventListener('load', function () { afterPaint(load); });

  /* --- events --------------------------------------------------------- */

  function amountBucket(value) {
    var n = parseFloat(String(value || '').replace(/[^0-9.]/g, ''));
    if (!isFinite(n) || n <= 0) return 'unknown';
    if (n < 10) return 'under_10';
    if (n < 25) return '10_24';
    if (n < 50) return '25_49';
    if (n < 100) return '50_99';
    return '100_plus';
  }

  document.addEventListener('click', function (e) {
    var t = e.target;
    if (!t || !t.closest) return;
    var planner = t.closest('#pv2');
    if (planner) {
      if (t.closest('a[data-add]')) send('plan_trip_add_stop');
      if (t.closest('[data-share]')) send('plan_trip_share');
      if (t.closest('[data-print]')) send('plan_trip_print');
    }
    var a = t.closest('a[href]');
    if (!a) return;
    var url;
    try { url = new URL(a.href, location.href); } catch (err) { return; }
    var local = url.origin === location.origin;
    if (local && url.pathname.indexOf('/go/tour/') === 0) {
      send('outbound_click', { link_type: 'tour' });
    } else if (local && url.pathname.indexOf('/go/lodging/') === 0) {
      send('outbound_click', { link_type: 'lodging' });
    } else if (/(^|\.)amazon\.[a-z.]+$|(^|\.)amzn\.to$/i.test(url.hostname)) {
      send('outbound_click', { link_type: 'amazon' });
    } else if (!local && /^https?:$/.test(url.protocol) &&
               (a.classList.contains('catalog-map-link') || a.hasAttribute('data-official-site') ||
                /official/i.test(a.textContent || ''))) {
      send('outbound_click', { link_type: 'official_site', link_domain: url.hostname });
    }
  }, { capture: true, passive: true });

  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (!form || !form.matches) return;
    var action;
    try { action = new URL(form.action || location.href, location.href).pathname; } catch (err) { action = ''; }
    if (form.matches('.newsletter-form')) {
      send('newsletter_signup');
    } else if (form.matches('.store-waitlist-form')) {
      send('waitlist_signup');
    } else if (action.indexOf('/tours/interest/') === 0) {
      send('group_trip_interest');
    } else if (form.matches('[data-support-form]')) {
      var picked = form.querySelector('input[name="amount"]:checked');
      var value = picked ? picked.value : '';
      if (value === 'other') {
        var custom = form.querySelector('input[name="custom_amount"]');
        value = custom ? custom.value : '';
      }
      send('support_checkout_start', { amount_bucket: amountBucket(value) });
    } else if (action === '/search/') {
      var q = form.querySelector('input[name="query"]');
      send('site_search', { query_length: q ? q.value.trim().length : 0 });
    }
  }, { capture: true });

  // Map pins: Leaflet adds a .map-popup to the page when a pin opens.
  if (document.querySelector('.leaflet-container, [data-sites-url]') && window.MutationObserver) {
    var lastSlug = '', lastAt = 0;
    new MutationObserver(function (records) {
      records.forEach(function (rec) {
        Array.prototype.forEach.call(rec.addedNodes, function (node) {
          if (node.nodeType !== 1) return;
          var popup = node.matches('.map-popup') ? node : node.querySelector && node.querySelector('.map-popup');
          var link = popup && popup.querySelector('a.map-popup-link');
          if (!link) return;
          var parts = new URL(link.href, location.href).pathname.split('/').filter(Boolean);
          var slug = parts[parts.length - 1] || '';
          var now = Date.now();
          if (slug && (slug !== lastSlug || now - lastAt > 1000)) {
            lastSlug = slug; lastAt = now;
            send('map_pin_open', { site_slug: slug });
          }
        });
      });
    }).observe(document.body, { childList: true, subtree: true });
  }
})();
