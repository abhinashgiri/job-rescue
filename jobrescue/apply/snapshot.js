// Runs inside one frame. Tags visible interactive elements with a stable `data-jr-ref`
// and returns a compact description of the page. It only reads and tags: it never
// clicks, types or dispatches events, and it marks human checks without touching them.
//
// args.start: first free ref number (the Python side keeps it growing for the whole run,
// so a ref is never reused for another element, even after a navigation).
(args) => {
  const MAX_ELEMENTS = 500;
  const MAX_OPTIONS = 60;
  const LABEL_CAP = 600;
  const VALUE_CAP = 300;
  let next = (args && args.start) || 1;

  const CHECK_URL = /recaptcha|hcaptcha|challenges\.cloudflare\.com|turnstile|arkoselabs|funcaptcha|captcha-delivery|px-captcha|geetest/i;
  const CHECK_TEXT = /(i\s*(am|['\u2019]m)\s*not\s*a\s*robot|verify\s+(that\s+)?you\s*(are|['\u2019]re)\s*(a\s+)?human|are\s+you\s+(a\s+)?(human|robot)|prove\s+you\s*(are|['\u2019]re)\s*(a\s+)?human|press\s*(&|and)\s*hold|captcha)/i;
  const CHECK_BOX = '[data-human-check],.g-recaptcha,.h-captcha,.cf-turnstile,#FunCaptcha,[id*="funcaptcha" i],#px-captcha,[data-sitekey]';
  const INTERACTIVE = [
    'input', 'textarea', 'select', 'button', 'a[href]', 'summary',
    '[role=button]', '[role=link]', '[role=checkbox]', '[role=radio]', '[role=combobox]',
    '[role=listbox]', '[role=option]', '[role=switch]', '[role=tab]', '[role=menuitem]',
    '[role=menuitemradio]', '[role=menuitemcheckbox]', '[role=textbox]',
    '[contenteditable=""]', '[contenteditable=true]', '[class*="select__option"]',
  ].join(',');
  const CONTROL = 'input:not([type=hidden]),select,textarea';
  const SKIP_TEXT = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'SELECT', 'OPTION', 'TEXTAREA', 'SVG']);

  const safe = (fn, fallback) => { try { return fn(); } catch (e) { return fallback; } };
  const squash = (s) => String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
  const cap = (s, n) => (s.length > n ? s.slice(0, n) + '\u2026' : s);
  const matches = (el, sel) => safe(() => el.matches(sel), false);
  // closest() that also climbs out of open shadow roots.
  const closest = (el, sel) => {
    let node = el;
    while (node) {
      const hit = safe(() => node.closest(sel), null);
      if (hit) return hit;
      const root = safe(() => node.getRootNode(), null);
      node = root && root.host ? root.host : null;
    }
    return null;
  };

  const visible = (el) => safe(() => {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return false;
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility !== 'visible') return false;
    // Parked outside the document (usually a decoy or a screen-reader helper).
    if (r.right + window.scrollX <= 0 || r.bottom + window.scrollY <= 0) return false;
    return true;
  }, false);

  // Text of a node without scripts, option lists and typed values.
  const textOf = (node, limit) => {
    const parts = [];
    let size = 0;
    const visit = (n) => {
      if (!n || size > limit) return;
      if (n.nodeType === 3) {
        const t = squash(n.nodeValue);
        if (t) { parts.push(t); size += t.length; }
        return;
      }
      if (n.nodeType !== 1 && n.nodeType !== 11) return;
      if (n.nodeType === 1) {
        if (SKIP_TEXT.has(n.tagName.toUpperCase())) return;
        if (safe(() => getComputedStyle(n).display === 'none', false)) return;
      }
      for (const child of n.childNodes) visit(child);
    };
    visit(node);
    return cap(squash(parts.join(' ')), limit);
  };

  const byIds = (el, attr) => {
    const ids = squash(el.getAttribute(attr)).split(' ').filter(Boolean);
    const root = safe(() => el.getRootNode(), document);
    return squash(ids.map((id) => {
      const target = safe(() => root.getElementById(id), null) || document.getElementById(id);
      return target ? textOf(target, LABEL_CAP) : '';
    }).join(' '));
  };

  // Nearest text before the element, without jumping over another form control.
  const textBefore = (el) => {
    let node = el;
    for (let up = 0; up < 5 && node && node !== document.body; up += 1) {
      let sib = node.previousSibling;
      while (sib) {
        if (sib.nodeType === 1 && (matches(sib, CONTROL) || safe(() => sib.querySelector(CONTROL), null))) return '';
        const t = textOf(sib, 300);
        if (t.length > 1) return t;
        sib = sib.previousSibling;
      }
      node = node.parentElement;
    }
    return '';
  };

  const headingBefore = (el) => {
    let node = el;
    for (let up = 0; up < 8 && node && node !== document.body; up += 1) {
      let sib = node.previousElementSibling;
      while (sib) {
        if (/^H[1-6]$/.test(sib.tagName)) return textOf(sib, 120);
        const inner = safe(() => Array.from(sib.querySelectorAll('h1,h2,h3,h4,h5,h6')).pop(), null);
        if (inner && visible(inner)) return textOf(inner, 120);
        sib = sib.previousElementSibling;
      }
      node = node.parentElement;
    }
    return '';
  };

  const kindOf = (el) => {
    const tag = el.tagName.toLowerCase();
    const role = squash(el.getAttribute('role')).toLowerCase();
    const type = tag === 'input' ? (el.type || 'text').toLowerCase() : '';
    if (tag === 'select') return 'select';
    if (type === 'checkbox' || type === 'radio' || type === 'file') return type;
    if (['submit', 'button', 'image', 'reset'].includes(type)) return 'button';
    if (role === 'combobox') return 'combobox';
    if (role === 'menuitemradio') return 'radio';
    if (role === 'menuitemcheckbox') return 'checkbox';
    if (['checkbox', 'radio', 'switch', 'option', 'listbox', 'tab', 'menuitem', 'link', 'button'].includes(role)) return role;
    if (matches(el, '[class*="select__option"]')) return 'option';
    if (tag === 'textarea') return 'textarea';
    if (tag === 'input') return el.getAttribute('list') || el.getAttribute('aria-autocomplete') ? 'combobox' : 'text';
    if (tag === 'button' || tag === 'summary') return 'button';
    if (tag === 'a') return 'link';
    return 'text'; // role=textbox / contenteditable
  };

  const FIELD_KINDS = new Set(['text', 'textarea', 'select', 'checkbox', 'radio', 'file', 'combobox', 'switch', 'listbox']);

  const ownText = (el) => {
    if (el.tagName === 'INPUT') return squash(el.value) || squash(el.alt) || squash(el.title);
    const t = textOf(el, LABEL_CAP);
    if (t) return t;
    const img = safe(() => el.querySelector('img[alt],svg title,[aria-label]'), null);
    return squash(el.title) || (img ? squash(img.getAttribute('alt') || img.getAttribute('aria-label') || img.textContent) : '');
  };

  const labelOf = (el, kind) => {
    const isField = FIELD_KINDS.has(kind);
    const fromIds = byIds(el, 'aria-labelledby');
    if (fromIds) return cap(fromIds, LABEL_CAP);
    if (isField && el.labels && el.labels.length) {
      const t = squash(Array.from(el.labels).map((l) => textOf(l, LABEL_CAP)).join(' '));
      if (t) return cap(t, LABEL_CAP);
    }
    if (!isField) {
      const t = ownText(el);
      if (t) return cap(t, LABEL_CAP);
    }
    const aria = squash(el.getAttribute('aria-label'));
    if (aria) return cap(aria, LABEL_CAP);
    if (isField) {
      if (['checkbox', 'radio', 'switch'].includes(kind)) {
        if (el.tagName !== 'INPUT') { const t = ownText(el); if (t) return cap(t, LABEL_CAP); }
        // <input type=checkbox> text without a <label>: the text usually follows the box.
        let sib = el.nextSibling;
        while (sib) {
          if (sib.nodeType === 1 && matches(sib, CONTROL)) break;
          const t = textOf(sib, LABEL_CAP);
          if (t) return t;
          sib = sib.nextSibling;
        }
      }
      const before = textBefore(el);
      if (before) return cap(before, LABEL_CAP);
    }
    return cap(squash(el.getAttribute('placeholder')) || squash(el.title) || squash(el.getAttribute('name')) || squash(el.id), LABEL_CAP);
  };

  const groupOf = (el, kind, label) => {
    const fs = closest(el, 'fieldset');
    if (fs) {
      const legend = safe(() => fs.querySelector('legend'), null);
      const t = legend ? textOf(legend, 300) : byIds(fs, 'aria-labelledby') || squash(fs.getAttribute('aria-label'));
      if (t) return t;
    }
    const g = closest(el, '[role=radiogroup],[role=group]');
    if (g) {
      const t = byIds(g, 'aria-labelledby') || squash(g.getAttribute('aria-label'));
      if (t) return cap(t, 300);
    }
    if ((kind === 'radio' || kind === 'checkbox') && el.name) {
      let box = el.parentElement;
      const all = safe(() => Array.from(el.getRootNode().querySelectorAll('input[type=' + kind + ']')).filter((o) => o.name === el.name), []);
      while (box && all.length > 1 && !all.every((o) => box.contains(o))) box = box.parentElement;
      const t = box && all.length > 1 ? textBefore(box) : '';
      if (t) return t;
    }
    const vague = kind === 'file' && (label.length < 3 || /^(attach|upload|choose|browse|select|drop|drag|add)\b/i.test(label));
    if (vague || (kind === 'button' && (el.hasAttribute('aria-pressed') || /^(yes|no)$/i.test(label)))) {
      const t = textBefore(kind === 'file' ? el : el.parentElement || el);
      if (t && t !== label) return t;
    }
    return headingBefore(el);
  };

  const valueOf = (el, kind) => {
    const tag = el.tagName;
    if (kind === 'select') {
      return squash(Array.from(el.selectedOptions || []).map((o) => o.label || o.textContent).join(', '));
    }
    if (kind === 'file') return Array.from(el.files || []).map((f) => f.name).join(', ');
    if (tag === 'INPUT' || tag === 'TEXTAREA') {
      const v = String(el.value || '');
      if (v || kind !== 'combobox') return cap(v.trim(), VALUE_CAP);
    }
    if (kind === 'combobox') {
      // react-select style widgets show the choice next to an empty input.
      const box = closest(el, '[class*="control"]');
      const chosen = box && safe(() => box.querySelector('[class*="single-value"],[class*="singleValue"],[class*="multi-value__label"]'), null);
      if (chosen) return textOf(chosen, VALUE_CAP);
      return tag === 'INPUT' ? '' : textOf(el, VALUE_CAP);
    }
    if (el.isContentEditable) return textOf(el, VALUE_CAP);
    return '';
  };

  const tri = (v) => (v === 'true' ? true : v === 'false' ? false : null);

  const isHumanCheck = (el, label) => {
    if (closest(el, CHECK_BOX)) return true;
    if (CHECK_TEXT.test(label) && label.length < 200) return true;
    if (/captcha/i.test(squash(el.id) + ' ' + squash(el.getAttribute('name')))) return true;
    return false;
  };

  const out = {
    url: location.href, title: squash(document.title), headings: [], errors: [], text: '',
    elements: [], cut: 0, focused: '', human_text: false, next: next,
  };
  const seenRefs = new Set();
  const seenErrors = new Set();
  const refFor = (el) => {
    let ref = el.getAttribute('data-jr-ref') || '';
    if (!/^e\d+$/.test(ref) || seenRefs.has(ref) || Number(ref.slice(1)) >= next) {
      ref = 'e' + next;
      next += 1;
      el.setAttribute('data-jr-ref', ref);
    }
    seenRefs.add(ref);
    return ref;
  };
  const pushError = (t) => {
    const text = cap(squash(t), 240);
    if (text.length > 1 && !seenErrors.has(text) && out.errors.length < 15) {
      seenErrors.add(text);
      out.errors.push(text);
    }
  };

  let active = document.activeElement;
  while (active && active.shadowRoot && active.shadowRoot.activeElement) active = active.shadowRoot.activeElement;

  const emit = (el) => {
    const kind = kindOf(el);
    const type = el.tagName === 'INPUT' ? (el.type || 'text').toLowerCase() : '';
    if (type === 'hidden') return;
    let shown = visible(el);
    if (!shown && (kind === 'checkbox' || kind === 'radio')) {
      // Custom-styled boxes hide the input and show its label.
      shown = !!(el.labels && Array.from(el.labels).some(visible));
    }
    if (!shown && kind === 'file') shown = true; // almost always hidden behind a styled button
    if (!shown) return;
    if (type !== 'file' && FIELD_KINDS.has(kind) && ['INPUT', 'TEXTAREA'].includes(el.tagName)
        && el.getAttribute('aria-hidden') === 'true' && el.tabIndex < 0) return; // widget helper input
    if (out.elements.length >= MAX_ELEMENTS) { out.cut += 1; return; }

    const label = labelOf(el, kind);
    const item = {
      ref: refFor(el), kind: kind, type: type, label: label, group: groupOf(el, kind, label),
      value: '', required: false, disabled: false,
    };
    if (item.group === label) item.group = '';
    const isPassword = type === 'password';
    if (isPassword) item.filled = !!el.value;
    else if (FIELD_KINDS.has(kind) && !['checkbox', 'radio', 'switch'].includes(kind)) item.value = valueOf(el, kind);
    if (FIELD_KINDS.has(kind)) {
      item.required = !!el.required || el.getAttribute('aria-required') === 'true'
        || /(\*|\u2731|\(required\))\s*$/i.test(label);
      const ph = squash(el.getAttribute('placeholder'));
      if (ph && ph !== label) item.placeholder = cap(ph, 80);
    }
    item.disabled = !!el.disabled || el.getAttribute('aria-disabled') === 'true';
    if (['checkbox', 'radio', 'switch'].includes(kind)) {
      item.checked = el.tagName === 'INPUT' ? !!el.checked : tri(el.getAttribute('aria-checked')) === true;
    }
    if (kind === 'button' || kind === 'option' || kind === 'tab') {
      const on = tri(el.getAttribute('aria-pressed'));
      const sel = tri(el.getAttribute('aria-selected'));
      if (on !== null || sel !== null) item.selected = on === true || sel === true;
    }
    const expanded = tri(el.getAttribute('aria-expanded'));
    if (expanded !== null) item.expanded = expanded;
    if (kind === 'select') {
      const options = Array.from(el.options || []);
      item.options = options.slice(0, MAX_OPTIONS).map((o) => cap(squash(o.label || o.textContent), 120));
      item.options_total = options.length;
      if (el.multiple) item.multiple = true;
    }
    if (kind === 'file' && el.accept) item.accept = cap(el.accept, 200);
    if (kind === 'button') {
      item.submits = (el.tagName === 'BUTTON' && el.type === 'submit' && !!el.form)
        || type === 'submit' || type === 'image';
    }
    if (el.getAttribute('aria-invalid') === 'true') {
      item.invalid = byIds(el, 'aria-errormessage') || byIds(el, 'aria-describedby') || 'marked invalid';
      pushError((label ? label + ': ' : '') + item.invalid);
    }
    if (isHumanCheck(el, label)) item.human_check = true;
    if (el === active) out.focused = item.ref;
    out.elements.push(item);
  };

  const emitCheckWidget = (el, label, passive) => {
    if (!visible(el)) return;
    const item = { ref: refFor(el), kind: 'human_check', type: '', label: label, group: '', value: '', required: false, disabled: false, human_check: true };
    if (passive) item.passive = true;
    const box = safe(() => el.querySelector('input[type=checkbox],[role=checkbox]'), null);
    if (box) item.checked = box.tagName === 'INPUT' ? !!box.checked : box.getAttribute('aria-checked') === 'true';
    out.elements.push(item);
  };

  const visit = (el) => {
    const tag = el.tagName;
    if (tag === 'IFRAME') {
      const src = squash(el.src);
      const about = src + ' ' + squash(el.title);
      if (CHECK_URL.test(about) || CHECK_TEXT.test(squash(el.title))) {
        const passive = /[?&]size=invisible/.test(src);
        emitCheckWidget(el, squash(el.title) || 'human check', passive);
      }
      return;
    }
    if (matches(el, '[data-human-check]') && !matches(el, INTERACTIVE)) {
      emitCheckWidget(el, textOf(el, 160) || 'human check', false);
      return;
    }
    if (/^H[1-4]$/.test(tag) && out.headings.length < 12 && visible(el)) {
      const t = textOf(el, 160);
      if (t) out.headings.push(t);
    }
    if (matches(el, '[role=alert],[aria-live=assertive],[class*="error" i],[class*="invalid-feedback" i]')
        && !matches(el, CONTROL) && visible(el) && !safe(() => el.querySelector(CONTROL), null)) {
      const t = textOf(el, 260);
      if (t && t.length <= 240) pushError(t);
    }
    if (matches(el, INTERACTIVE)) emit(el);
  };

  const walk = (root, depth) => {
    for (const el of root.querySelectorAll('*')) {
      safe(() => visit(el), null);
      if (el.shadowRoot && depth < 6) walk(el.shadowRoot, depth + 1);
    }
  };
  walk(document, 0);

  const body = safe(() => String(document.body.innerText || ''), '');
  out.text = cap(body.split('\n').map(squash).filter(Boolean).join('\n'), 5000);
  out.human_text = /(verify\s+(that\s+)?you\s*(are|['\u2019]re)\s*(a\s+)?human|checking (if the site connection is secure|your browser)|complete the security check)/i.test(out.text);
  out.next = next;
  return out;
}
