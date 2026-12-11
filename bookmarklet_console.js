window.__ATS_PROFILE__={"_readme":["Prefilled from the resume on file. Fill the empty strings, then run: python build_bookmarklet.py","Anything left as \"\" is skipped by the script and listed under 'needs you' on the page.","Experience fields are dropdowns: the script matches by number, so \"20\" picks \"20+ Years\".","CTC values are in Lakhs (INR) because that is how Indian Greenhouse forms ask.","workAuthorization / requireSponsorship accept \"yes\" or \"no\".","If a Greenhouse dropdown has no matching option, the script reports it instead of guessing.","The resume file input is never touched: browsers block it. You attach the PDF by hand."],"firstName":"Doddabasayya","lastName":"ShivayogiMath","preferredName":"Shivayogi","email":"muttu2244@gmail.com","phone":"+91-9900455663","country":"India","city":"Bengaluru","locationPreference":"Bengaluru","linkedin":"https://www.linkedin.com/in/shivayogi-math-dc-967a886/","website":"https://github.com/muttu2244","currentCompany":"Streamline","currentDesignation":"AI Lead","totalExperienceYears":"20","relevantExperienceYears":"20","currentCtcLakhs":"43","expectedCtcLakhs":"55","noticePeriodDays":"60","workAuthorization":"yes","requireSponsorship":"no","startDate":"After 60 Days","education":{"school":"Other","degree":"Master's Degree","discipline":"Computer Science","startMonth":"Oct","startYear":"2000","endMonth":"Dec","endYear":"2003"},"answers":{"didYouKnowCompany":"Yes","howDidYouKnow":"LinkedIn","oneWord":"Impact","whyThisRole":"Suits my profile and work","additionalInformation":""},"certify":true};
/* ATS autofill - fills the visible fields on a Greenhouse or Ashby application form.
 * Never uploads a file, never clicks Submit, never solves a CAPTCHA.
 * Values come from window.__ATS_PROFILE__, which build_bookmarklet.py inlines.
 */
(function () {
  var P = window.__ATS_PROFILE__ || {};
  var filled = [], needsYou = [], noMatch = [];

  function norm(s) {
    return String(s || '').replace(/\*/g, '').replace(/\s+/g, ' ').trim().toLowerCase();
  }
  function get(path) {
    return path.split('.').reduce(function (o, k) { return o && o[k]; }, P);
  }
  function sleep(ms) {
    return new Promise(function (r) { setTimeout(r, ms); });
  }

  function setValue(el, value) {
    if (!el || value === undefined || value === null || value === '') return false;
    var proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    var desc = Object.getOwnPropertyDescriptor(proto, 'value');
    try { el.focus(); } catch (e) {}
    desc.set.call(el, String(value));
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
    try { el.blur(); } catch (e) {}
    return true;
  }

  function visibleOptions() {
    return Array.prototype.slice.call(document.querySelectorAll('[role="option"]'))
      .filter(function (o) { return o.offsetParent !== null; });
  }

  /* react-select (Greenhouse) only opens when the mousedown lands on .select__control,
     not on the wrapper or the inner input, so retarget to the control when there is one. */
  function clickTarget(el) {
    try {
      var shell = el.closest('.select-shell') || el.closest('.select__container');
      var ctrl = shell && shell.querySelector('.select__control');
      if (ctrl) return ctrl;
    } catch (e) {}
    return el;
  }

  function menuIsOpen(el, node) {
    if (el.getAttribute('aria-expanded') === 'true') return true;
    return String((node && node.className) || '').indexOf('menu-is-open') >= 0;
  }

  async function openMenu(el) {
    try { el.focus(); } catch (e) {}
    var node = clickTarget(el);
    if (menuIsOpen(el, node)) return true;
    var seq = ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'];
    for (var i = 0; i < seq.length; i++) {
      var t = seq[i];
      var Ctor = t === 'pointerdown' ? PointerEvent : MouseEvent;
      try {
        node.dispatchEvent(new Ctor(t, { bubbles: true, cancelable: true, button: 0, pointerId: 1, isPrimary: true }));
      } catch (e) {}
    }
    await sleep(150);
    if (!visibleOptions().length) {
      var keys = [['ArrowDown', 40], [' ', 32]];
      for (var k = 0; k < keys.length; k++) {
        el.dispatchEvent(new KeyboardEvent('keydown', {
          key: keys[k][0], keyCode: keys[k][1], which: keys[k][1], bubbles: true
        }));
        await sleep(120);
        if (visibleOptions().length) break;
      }
    }
    if (!visibleOptions().length) await sleep(200);
    return visibleOptions().length > 0;
  }

  /* exactOnly: only a whole-option match counts. Used before typing, because a fuzzy
     match on the unfiltered list is dangerous - "Other" would hit MOTHERHOOD UNIVERSITY. */
  function matchIndex(texts, want, exactOnly) {
    var i = texts.indexOf(want);
    if (i >= 0) return i;
    if (exactOnly) return -1;
    for (i = 0; i < texts.length; i++) if (texts[i].indexOf(want) === 0) return i;
    for (i = 0; i < texts.length; i++) if (texts[i].indexOf(want) >= 0) return i;
    for (i = 0; i < texts.length; i++) if (want.indexOf(texts[i]) >= 0 && texts[i].length > 1) return i;
    return -1;
  }

  function pickOption(want, exactOnly) {
    var opts = visibleOptions();
    var i = matchIndex(opts.map(function (o) { return norm(o.textContent); }), want, exactOnly);
    if (i < 0) return null;
    var target = opts[i];
    var label = target.textContent.replace(/\s+/g, ' ').trim();
    ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'].forEach(function (t) {
      var Ctor = t.indexOf('pointer') === 0 ? PointerEvent : MouseEvent;
      try {
        target.dispatchEvent(new Ctor(t, { bubbles: true, cancelable: true, button: 0, pointerId: 1, isPrimary: true }));
      } catch (e) {}
    });
    return label;
  }

  async function chooseOption(el, wanted) {
    var want = norm(wanted);
    if (!el || !want) return null;

    /* Only an exact match counts on the untyped list: fuzzy there can pick a
       different school or degree that merely contains the word. */
    await openMenu(el);
    var hit = pickOption(want, true);
    if (hit) { await sleep(120); return hit; }

    /* Greenhouse's city and school lists load from an API only once you type,
       so type the value and poll the filtered options - exact first. */
    try {
      var desc = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
      desc.set.call(el, String(wanted));
      el.dispatchEvent(new Event('input', { bubbles: true }));
    } catch (e) {}
    for (var w = 0; w < 10; w++) {
      await sleep(200);
      hit = pickOption(want, true);
      if (hit) { await sleep(120); return hit; }
    }

    /* still nothing exact: allow a prefix/contains match, but only over the
       filtered list, so the candidate set is already narrow. */
    hit = pickOption(want, false);
    if (hit) { await sleep(120); return hit; }

    try {
      el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, which: 27, bubbles: true }));
    } catch (e) {}
    return null;
  }

  /* ---------------- Greenhouse ---------------- */
  async function fillGreenhouse() {
    var F = new Map();
    Array.prototype.forEach.call(document.querySelectorAll('label[for]'), function (l) {
      var el = document.getElementById(l.getAttribute('for'));
      if (el) F.set(norm(l.textContent), el);
    });

    var TEXT = [
      ['first name', 'firstName'],
      ['last name', 'lastName'],
      ['preferred first name', 'preferredName'],
      ['email', 'email'],
      ['phone', 'phone'],
      ['linkedin profile', 'linkedin'],
      ['website', 'website'],
      ['current designation', 'currentDesignation'],
      ['current company', 'currentCompany'],
      ['current ctc (in lakhs - inr)', 'currentCtcLakhs'],
      ['expected ctc (in lakhs - inr)', 'expectedCtcLakhs'],
      ['notice period (in days)', 'noticePeriodDays'],
      ['start date year', 'education.startYear'],
      ['end date year', 'education.endYear']
    ];
    var COMBO = [
      ['country', 'country'],
      ['location (city)', 'city'],
      ['location preference', 'locationPreference'],
      ['total professional experience', 'totalExperienceYears'],
      ['relevant professional experience', 'relevantExperienceYears'],
      ['school', 'education.school'],
      ['degree', 'education.degree'],
      ['discipline', 'education.discipline'],
      ['start date month', 'education.startMonth'],
      ['end date month', 'education.endMonth']
    ];

    var i, label, el, val, matched;

    for (i = 0; i < TEXT.length; i++) {
      if (!F.has(TEXT[i][0])) continue;
      el = F.get(TEXT[i][0]);
      if (el.type === 'file') { needsYou.push(TEXT[i][0] + ' (file: attach by hand)'); continue; }
      val = get(TEXT[i][1]);
      if (setValue(el, val)) filled.push(TEXT[i][0] + ' -> ' + val);
      else needsYou.push(TEXT[i][0]);
    }

    for (i = 0; i < COMBO.length; i++) {
      if (!F.has(COMBO[i][0])) continue;
      el = F.get(COMBO[i][0]);
      val = get(COMBO[i][1]);
      if (val === '' || val === undefined) { needsYou.push(COMBO[i][0]); continue; }
      matched = await chooseOption(el, val);
      if (matched) filled.push(COMBO[i][0] + ' -> ' + matched);
      else noMatch.push(COMBO[i][0] + ' (no option matching "' + val + '")');
    }

    /* company-specific questions: matched by wording, not by id */
    var byPattern = [
      [/^did you know about/, 'answers.didYouKnowCompany', 'combo'],
      [/^how did you (come to know|hear)/, 'answers.howDidYouKnow', 'combo'],
      [/one word/, 'answers.oneWord', 'text']
    ];
    for (i = 0; i < byPattern.length; i++) {
      val = get(byPattern[i][1]);
      label = null; el = null;
      F.forEach(function (control, text) {
        if (!el && byPattern[i][0].test(text)) { label = text; el = control; }
      });
      if (!el || val === '') { if (el) needsYou.push(label); continue; }
      if (byPattern[i][2] === 'text') {
        if (setValue(el, val)) filled.push(label + ' -> ' + val);
      } else {
        matched = await chooseOption(el, val);
        if (matched) filled.push(label + ' -> ' + matched);
        else noMatch.push(label + ' (no option matching "' + val + '")');
      }
    }

    /* anything still required and empty gets surfaced */
    F.forEach(function (el, text) {
      if (el.type === 'file' || el.type === 'hidden') return;
      if (el.getAttribute('aria-required') !== 'true') return;
      if (el.value) return;
      if (needsYou.indexOf(text) < 0) needsYou.push(text + ' (required, empty)');
    });
  }

  /* ---------------- Ashby ---------------- */
  async function fillAshby() {
    var entries = Array.prototype.slice.call(document.querySelectorAll('[data-field-path]'));
    function entry(pat) {
      for (var i = 0; i < entries.length; i++) {
        var l = entries[i].querySelector('label');
        if (l && pat.test(norm(l.textContent))) return entries[i];
      }
      return null;
    }
    function control(e, sel) { return e ? e.querySelector(sel) : null; }

    function text(pat, value, name) {
      var e = entry(pat);
      var inp = control(e, 'input:not([type=hidden]):not([type=file]):not([type=checkbox]),textarea');
      if (!e) return;
      if (!inp) { needsYou.push(name); return; }
      if (setValue(inp, value)) filled.push(name + ' -> ' + value);
      else needsYou.push(name);
    }
    function yesNo(pat, value, name) {
      var e = entry(pat);
      if (!e) return;
      var want = String(value).toLowerCase().indexOf('y') === 0 ? 'yes' : 'no';
      var btn = e.querySelector('button[data-option="' + want + '"]');
      if (btn) { btn.click(); filled.push(name + ' -> ' + want); }
      else needsYou.push(name);
    }

    var full = [P.firstName, P.lastName].filter(Boolean).join(' ');
    text(/^legal name$/, full, 'Legal Name');
    text(/^preferred name/, P.preferredName, 'Preferred Name');
    text(/^email$/, P.email, 'Email');
    text(/^phone number$/, P.phone, 'Phone Number');
    text(/^where are you currently located/, P.city, 'Current location');
    text(/^when can you start/, P.startDate, 'Start date (verify the date widget)');
    yesNo(/^are you authorized to work/, P.workAuthorization, 'Work authorization');
    yesNo(/require sponsorship/, P.requireSponsorship, 'Sponsorship');
    text(/^additional information/, (P.answers || {}).additionalInformation, 'Additional Information');

    var cert = entry(/^i hereby certify/);
    if (cert && P.certify) {
      var cb = cert.querySelector('input[type=checkbox]');
      if (cb && !cb.checked) { cb.click(); filled.push('Certification -> checked'); }
    }

    var resume = document.querySelector('#_systemfield_resume, input[type=file]');
    if (resume) needsYou.push('Resume (file: attach by hand)');
    if (document.querySelector('.g-recaptcha, [data-sitekey], iframe[src*="recaptcha"]')) {
      needsYou.push('CAPTCHA present - solve it before Submit');
    }
  }

  /* ---------------- generic (any other ATS) ---------------- */
  /* No per-platform knowledge: find the visible control, work out what it is
     asking from its label/placeholder/name, then reuse setValue / chooseOption.
     Only fills what it can name with confidence; everything else is reported. */
  function labelOf(el) {
    var id = el.getAttribute('id');
    if (id) {
      var l = document.querySelector('label[for="' + id.replace(/"/g, '\\"') + '"]');
      if (l && norm(l.textContent)) return norm(l.textContent);
    }
    try {
      var wrap = el.closest('label');
      if (wrap && norm(wrap.textContent)) return norm(wrap.textContent);
    } catch (e) {}
    var aria = norm(el.getAttribute('aria-label') || (el.getAttribute('aria-labelledby') ? (document.getElementById(el.getAttribute('aria-labelledby')) || {}).textContent : ''));
    if (aria) return aria;
    if (norm(el.getAttribute('placeholder'))) return norm(el.getAttribute('placeholder'));
    var nm = norm(el.getAttribute('name') || '');
    if (nm) return nm.replace(/[_-]+/g, ' ').replace(/\[.*?\]/g, '').trim();
    return '';
  }

  function setSelect(sel, want) {
    var w = norm(want);
    var opts = Array.prototype.slice.call(sel.options || []);
    var idx = -1, i;
    for (i = 0; i < opts.length; i++) if (norm(opts[i].textContent) === w || norm(opts[i].value) === w) { idx = i; break; }
    if (idx < 0) for (i = 0; i < opts.length; i++) if (norm(opts[i].textContent).indexOf(w) >= 0) { idx = i; break; }
    if (idx < 0) return null;
    sel.selectedIndex = idx;
    sel.dispatchEvent(new Event('input', { bubbles: true }));
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    return opts[idx].textContent.replace(/\s+/g, ' ').trim();
  }

  async function fillGeneric() {
    var full = [P.firstName, P.lastName].filter(Boolean).join(' ');
    var SPEC = [
      [/^(first|given)\s*name/, 'firstName'],
      [/^(last|family|surname)\s*name/, 'lastName'],
      [/^(full|legal)\s*name|^name$|^your name/, 'fullName'],
      [/e-?mail/, 'email'],
      [/(phone|mobile|contact\s*(number|no))/, 'phone'],
      [/linkedin/, 'linkedin'],
      [/(github|portfolio|personal\s*(website|url)|website)/, 'website'],
      [/(current|present)\s*(designation|job\s*title|title|role)/, 'currentDesignation'],
      [/(current|present)\s*(company|employer|organi[sz]ation)/, 'currentCompany'],
      [/notice\s*period/, 'noticePeriodDays'],
      [/(total|overall)?\s*(years?|yrs?)\s*of\s*experience|total\s*experience|experience\s*\(\s*years/, 'totalExperienceYears'],
      [/(school|university|college|institute)/, 'education.school'],
      [/(degree|qualification)/, 'education.degree'],
      [/(discipline|speciali[sz]ation|major|field\s*of\s*study|stream)/, 'education.discipline'],
      [/(country)/, 'country'],
      [/(city|current\s*location|location)/, 'city']
    ];

    function valueFor(key) {
      if (key === 'fullName') return full;
      return get(key);
    }

    var controls = Array.prototype.slice.call(
      document.querySelectorAll('input, select, textarea')
    ).filter(function (el) {
      if (el.type === 'hidden' || el.disabled || el.readOnly) return false;
      if (el.offsetParent === null) return false;
      return true;
    });

    var seenRadio = {};
    var i, j, el, text, key, val, matched, any = 0;

    for (i = 0; i < controls.length; i++) {
      el = controls[i];
      if (el.type === 'file') { continue; }
      if (el.type === 'submit' || el.type === 'button' || el.type === 'image' || el.type === 'reset') continue;

      /* Consent / terms / certification checkboxes: tick them (not a CAPTCHA). */
      if (el.type === 'checkbox') {
        var cbText = (labelOf(el) + ' ' + (el.getAttribute('name') || '')).toLowerCase();
        if (/(agree|consent|terms|privacy|certif|acknowledge|confirm|i have read)/.test(cbText)) {
          if (!el.checked) { try { el.click(); } catch (e) {} }
          if (el.checked) { filled.push(labelOf(el).slice(0, 60) + ' -> checked'); any++; }
          else needsYou.push(labelOf(el).slice(0, 60) + ' (checkbox not ticked)');
        }
        continue;
      }

      if (el.type === 'radio') {
        var group = el.getAttribute('name') || '';
        if (!group || seenRadio[group]) continue;
        seenRadio[group] = 1;
        text = '';
        var groupEls = Array.prototype.slice.call(document.querySelectorAll('input[type=radio][name="' + group.replace(/"/g, '\\"') + '"]'));
        var opts = [];
        for (j = 0; j < groupEls.length; j++) opts.push(labelOf(groupEls[j]));

        /* The question normally sits beside the group, not in its labels: use a
           fieldset legend, else the nearest preceding block of text. Only if that
           fails, climb ancestors - for matching, never for display. */
        var q = '';
        var fs = groupEls[0].closest('fieldset');
        var lg = fs && fs.querySelector('legend');
        if (lg) q = norm(lg.textContent);
        if (!q) {
          var prev = (groupEls[0].closest('label') || groupEls[0]).previousElementSibling;
          for (j = 0; j < 3 && prev; j++) {
            var pt = norm(prev.textContent);
            if (pt && pt.length <= 200) { q = pt; break; }
            prev = prev.previousElementSibling;
          }
        }
        var matchText = q + ' ' + opts.join(' ');
        if (!q) {
          var box = groupEls[0].closest('label') || groupEls[0];
          for (j = 0; j < 4 && box && norm(box.textContent).length < 120; j++) box = box.parentElement;
          matchText += ' ' + (box ? norm(box.textContent) : '');
        }
        var shown = q || ('radio group "' + group + '"').slice(0, 60);

        var want = null;
        if (/(authori[sz]ed to work|work\s*permit|right to work|legally\s*(allowed|eligible))/.test(matchText)) want = P.workAuthorization;
        else if (/(sponsor)/.test(matchText)) want = P.requireSponsorship;
        if (!want) continue;
        var yn = String(want).toLowerCase().indexOf('y') === 0 ? 'yes' : 'no';
        var hitRadio = null;
        for (j = 0; j < groupEls.length; j++) {
          if (norm(opts[j]) === yn || norm(groupEls[j].value) === yn) { hitRadio = groupEls[j]; break; }
        }
        if (hitRadio) { hitRadio.click(); filled.push(shown + ' -> ' + yn); }
        else needsYou.push(shown);
        continue;
      }

      text = labelOf(el);
      if (!text) continue;

      /* CTC is stored in lakhs. A form asking in rupees or "per annum" must not
         receive 43 - flag it instead of submitting a nonsense number. */
      if (/(ctc|salary|compensation|package)/.test(text)) {
        if (/lakh/.test(text)) {
          key = /(expected|desired)/.test(text) ? 'expectedCtcLakhs' : 'currentCtcLakhs';
          val = get(key);
          if (setValue(el, val)) { filled.push(text.slice(0, 60) + ' -> ' + val + ' (lakhs)'); any++; }
        } else {
          needsYou.push(text.slice(0, 60) + ' (not in lakhs - enter by hand)');
          any++;
        }
        continue;
      }

      key = null;
      for (j = 0; j < SPEC.length; j++) if (SPEC[j][0].test(text)) { key = SPEC[j][1]; break; }
      if (!key) continue;
      val = valueFor(key);

      if (val === undefined || val === null || val === '') {
        needsYou.push(text.slice(0, 60) + ' (empty in profile.json)');
        any++;
        continue;
      }

      if (el.tagName === 'SELECT') {
        matched = setSelect(el, val);
        if (matched) { filled.push(text.slice(0, 60) + ' -> ' + matched); any++; }
        else noMatch.push(text.slice(0, 60) + ' (no option matching "' + val + '")');
        continue;
      }

      if (el.tagName !== 'TEXTAREA' && (el.getAttribute('role') === 'combobox' || el.getAttribute('aria-haspopup') === 'listbox')) {
        any++;
        matched = await chooseOption(el, val);
        if (matched) filled.push(text.slice(0, 60) + ' -> ' + matched);
        else noMatch.push(text.slice(0, 60) + ' (no option matching "' + val + '")');
        continue;
      }

      if (setValue(el, val)) { filled.push(text.slice(0, 60) + ' -> ' + val); any++; }
    }

    if (!any) {
      needsYou.push('No recognizable application form on this page - fill by hand.');
    }
  }

  /* ---------------- report panel ---------------- */
  function panel() {
    window.__ATS_REPORT = { filled: filled, needsYou: needsYou, noMatch: noMatch };
    var old = document.getElementById('__ats_panel');
    if (old) old.remove();
    var d = document.createElement('div');
    d.id = '__ats_panel';
    d.style.cssText = 'position:fixed;top:12px;right:12px;z-index:2147483647;width:340px;max-height:70vh;overflow:auto;background:#111;color:#eee;font:12px/1.5 -apple-system,Segoe UI,sans-serif;border:1px solid #444;border-radius:8px;padding:12px;box-shadow:0 8px 30px rgba(0,0,0,.5)';
    function sec(title, color, items) {
      if (!items.length) return '';
      return '<div style="margin:8px 0 2px;color:' + color + ';font-weight:600">' + title + ' (' + items.length + ')</div>' +
        items.map(function (s) { return '<div style="padding:1px 0;border-bottom:1px solid #222">' + s + '</div>'; }).join('');
    }
    d.innerHTML = '<div style="display:flex;justify-content:space-between;align-items:center"><b>ATS autofill</b>' +
      '<span id="__ats_close" style="cursor:pointer;color:#888;padding:0 4px">close</span></div>' +
      sec('Filled', '#6f6', filled) + sec('Needs you', '#fc6', needsYou) + sec('No option matched', '#f88', noMatch) +
      '<div style="margin-top:10px;color:#888">Resume and Submit are yours. Nothing was submitted.</div>';
    document.body.appendChild(d);
    document.getElementById('__ats_close').onclick = function () { d.remove(); };
  }

  (async function () {
    try {
      if (document.getElementById('application-form') || document.querySelector('[id="first_name"]')) {
        await fillGreenhouse();
      } else if (document.querySelector('[data-field-path]')) {
        await fillAshby();
      } else {
        await fillGeneric();
      }
    } catch (err) {
      needsYou.push('Script error: ' + err.message);
    }
    panel();
    if (window.console) {
      console.log('%c ATS autofill ', 'background:#111;color:#6f6', { filled: filled, needsYou: needsYou, noMatch: noMatch });
    }
  })();
})();
