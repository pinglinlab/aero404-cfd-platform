window.diffPane = function () {
  const ttl = 600000, key = 'aero404-diff-signed-settings-v2';
  const read = () => { try { return JSON.parse(localStorage.getItem(key)) || {}; } catch { return {}; } };
  const saved = read();
  let timer, listing, work, sequence = 0, cleanup;
  const post = (action, body, signal) => fetch('/api/diff/' + action, {
    method: 'POST', credentials: 'same-origin', cache: 'no-store', signal,
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
  }).then(async r => {
    if (!r.ok) { const data = await r.json().catch(() => ({})); throw new Error(typeof data.detail === 'string' ? data.detail : `Diff request failed (${r.status}).`); }
    return r;
  });
  return {
    pair: '', files: [], file: '', low: saved.low ?? -0.5, high: saved.high ?? 0.5,
    url: '', until: 0, label: '', resultRange: [], resultKey: '', loading: false, busy: false,
    note: '', zoomed: false, zoomOpen: false,
    init() {
      const expire = () => this.expire();
      const unload = () => { this.clear(); work?.abort(); listing?.abort(); };
      window.addEventListener('pageshow', expire);
      document.addEventListener('visibilitychange', expire);
      window.addEventListener('pagehide', unload);
      cleanup = () => { window.removeEventListener('pageshow', expire); document.removeEventListener('visibilitychange', expire); window.removeEventListener('pagehide', unload); unload(); };
    },
    destroy() { cleanup?.(); },
    clear() {
      clearTimeout(timer);
      if (this.url) URL.revokeObjectURL(this.url);
      this.url = ''; this.until = 0; this.resultKey = ''; this.zoomed = false; this.zoomOpen = false;
      if (this.$refs.diffZoom?.open) this.$refs.diffZoom.close();
    },
    expire() { if (this.url && Date.now() >= this.until) { this.clear(); this.note = 'Result expired. Press Generate to view it again.'; } },
    async context(main, sub, visible, signedIn) {
      if (!signedIn) { ++sequence; listing?.abort(); work?.abort(); this.busy = false; this.loading = false; this.pair = ''; this.files = []; this.clear(); return; }
      if (!visible) return;
      this.expire();
      const pair = JSON.stringify([main, sub]);
      if (pair === this.pair) return;
      this.pair = pair;
      const request = ++sequence;
      listing?.abort(); work?.abort();
      this.busy = false; this.files = []; this.loading = false; this.file = ''; this.clear();
      if (!main || !sub || main === sub) { this.note = 'Select two different cases as Main and Sub in Cases.'; return; }
      this.loading = true; this.note = 'Finding shared y_direction slices…';
      listing = new AbortController();
      try {
        const {files} = await (await post('options', {main, sub}, listing.signal)).json();
        if (request !== sequence) return;
        this.files = files;
        const previous = read().file;
        this.file = files.includes(previous) ? previous : files.includes('UT_static_p.png') ? 'UT_static_p.png' : files[0] || '';
        this.note = files.length ? '' : 'Both cases need UT_static_p.png in y_direction.';
      } catch (e) { if (request === sequence) { this.pair = ''; this.note = e.message; } }
      finally { if (request === sequence) this.loading = false; }
    },
    remember() { try { localStorage.setItem(key, JSON.stringify({file: this.file, low: this.low, high: this.high})); } catch {} },
    settingsKey() { return JSON.stringify([this.pair, this.file, Number(this.low), Number(this.high)]); },
    valid() { const lo=Number(this.low),hi=Number(this.high); return this.files.includes(this.file) && lo>=-6 && lo<0 && hi>0 && hi<=6; },
    scaleZero() { const [lo,hi]=this.resultRange; return 100 * -lo / (hi-lo); },
    async generate() {
      if (this.busy || !this.valid() || this.settingsKey() === this.resultKey) return;
      const [main, sub] = JSON.parse(this.pair), request = sequence, file = this.file, low = Number(this.low), high = Number(this.high), signature = this.settingsKey();
      this.remember(); this.busy = true; this.note = 'Generating…';
      work = new AbortController();
      try {
        const blob = await (await post('generate', {main,sub,file,low,high}, work.signal)).blob();
        if (request !== sequence) return;
        this.clear(); this.url = URL.createObjectURL(blob); this.resultKey = signature;
        this.label = file; this.resultRange = [low, high]; this.note = '';
        this.until = Date.now() + ttl; timer = setTimeout(() => this.expire(), ttl);
      } catch (e) { if (request === sequence) this.note = e.message; }
      finally { if (request === sequence) this.busy = false; }
    },
  };
};
