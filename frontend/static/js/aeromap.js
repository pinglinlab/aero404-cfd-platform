// Aeromap: batch attitude sweep in Add Case, and the Aeromap plot page. Wraps platform().
(function () {
  const SWEEP = [
    { key: 'pitch', param: 'pitch_angle', label: 'pitch_angle', unit: '°' },
    { key: 'roll', param: 'roll_angle', label: 'roll_angle', unit: '°' },
    { key: 'yaw', param: 'yaw_angle', label: 'yaw_angle', unit: '°' },
    { key: 'rh_mm', param: 'ride_height', label: 'ride_height', unit: 'mm', toUi: (m) => m * 1000 },
    { key: 'v', param: 'free_stream_velocity', label: 'free_stream_velocity', unit: 'm/s' },
  ];
  const SWEPT_PARAMS = new Set(SWEEP.map((s) => s.param).concat('simulation_type'));
  // FRH / RRH from the pitch rotation in transform.java: rotation about axis [-1, 0, 0] around the
  // pitch centre (y = PITCH_CENTER_Y_M, z = mid-wheelbase). RH is the static height at both axles before
  // pitching. FRONT_SIGN = +1 means the front axle is at +z (positive pitch raises the front).
  const WHEELBASE_M = 1.535;
  const PITCH_CENTER_Y_M = 0.05;
  const FRONT_SIGN = 1;
  function axleHeights(rhM, pitchDeg) {
    const th = pitchDeg * Math.PI / 180, common = PITCH_CENTER_Y_M + (rhM - PITCH_CENTER_Y_M) * Math.cos(th);
    const tilt = FRONT_SIGN * (WHEELBASE_M / 2) * Math.sin(th);
    return { frh: (common + tilt) * 1000, rrh: (common - tilt) * 1000 }; // mm
  }
  // Straight runs a half car: CLA and downforce are doubled for plotting only (Result.dat is unchanged).
  const HALF_CAR_KEYS = (key) => /^mean_Cla$/i.test(key) || /_DF$/i.test(key);
  const TYPES = { 1: 'Straight', 2: 'Yaw', 3: 'Cornering' };

  const round2 = (x) => Math.round(Number(x) * 100) / 100;
  const num = (x) => { const s = round2(x).toFixed(2).replace(/0+$/, '').replace(/\.$/, ''); return s === '-0' ? '0' : s; };
  const family = (simType) => (Number(simType) === 3 ? 'c' : 's');
  function linspace(a, b, n) {
    a = round2(a); b = round2(b);
    if (a === b) return [a];
    return Array.from({ length: n }, (_, i) => round2(a + (b - a) * i / (n - 1)));
  }
  function aeromapName(prefix, simType, p) {
    return `${prefix}${family(simType)}_pitch${num(p.pitch)}_roll${num(p.roll)}_yaw${num(p.yaw)}_RH${num(p.rh_mm)}_v${num(p.v)}`;
  }
  function parseGroup(name) { // CASE_700s_pitch... -> { base: 'CASE_700', fam: 's' }
    const m = /^(.*?)([sc])_pitch/.exec(name);
    return m ? { base: m[1], fam: m[2] } : null;
  }

  window.aeroAeromap = { linspace, aeromapName, num, parseGroup, HALF_CAR_KEYS, axleHeights }; // exposed for tests
  if (typeof window.platform !== 'function') return;

  const base = window.platform;
  window.platform = function () {
    const app = base();
    const orig = { openAdd: app.openAdd, createJob: app.createJob, selectTab: app.selectTab,
                   loadCases: app.loadCases, typeLabel: app.typeLabel };
    const at = app.tabs.findIndex((t) => t.id === '3d');
    app.tabs.splice(at >= 0 ? at + 1 : app.tabs.length, 0, { id: 'aeromap', label: 'Aeromap',
      icon: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4v16h16"/><circle cx="9" cy="14" r="1.6"/><circle cx="13" cy="10" r="1.6"/><circle cx="17" cy="7" r="1.6"/><circle cx="15" cy="15" r="1.6"/></svg>' });
    const freshAm = () => ({ enabled: false, type: 3, applied: '', points: [], previewOpen: false, busy: false, checking: false,
      sweep: Object.fromEntries(SWEEP.map((s) => [s.key, { from: 0, to: 0, count: 1 }])) });

    return Object.assign(app, {
      // ---------------------------------------------------------------- Add Case: aeromap mode
      am: freshAm(), // sweep must exist before Add Case is first opened: the rows are rendered (hidden)

      async openAdd() {
        await orig.openAdd.call(this);
        const p = this.newJob.parameters, am = freshAm();
        for (const s of SWEEP) {
          const v = round2(s.toUi ? s.toUi(Number(p[s.param])) : Number(p[s.param]));
          am.sweep[s.key] = { from: Number.isFinite(v) ? v : 0, to: Number.isFinite(v) ? v : 0, count: 1 };
        }
        this.am = am;
      },
      amSweepDefs() { return SWEEP; },
      amOtherParams() { return Object.keys(this.newJob.parameters || {}).filter((k) => !SWEPT_PARAMS.has(k)); },
      amLocked(key) { const s = this.am.sweep[key]; return !s || round2(s.from) === round2(s.to); },
      amCount(key) { return this.amLocked(key) ? 1 : Math.floor(Number(this.am.sweep[key].count)); },
      amValues(key) { const s = this.am.sweep[key]; return linspace(s.from, s.to, this.amCount(key)); },
      amTilted() { return ['roll', 'yaw'].some((k) => this.amValues(k).some((v) => v !== 0)); },
      amSimType() { return this.amTilted() ? Number(this.am.type) : 1; },
      amInvalid() {
        if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,80}$/.test(this.newJob.case_name || '')) return 'Enter a name prefix (letters, numbers, . _ -)';
        for (const s of SWEEP) {
          const r = this.am.sweep[s.key];
          if (![r.from, r.to].every((x) => x !== '' && Number.isFinite(Number(x)))) return `${s.label}: enter numbers`;
          if (!this.amLocked(s.key) && !(Number.isInteger(Number(r.count)) && Number(r.count) >= 2)) return `${s.label}: number of cases must be an integer ≥ 2`;
        }
        return '';
      },
      amSignature() {
        return JSON.stringify([this.newJob.case_name, this.am.sweep, this.amSimType(), this.newJob.parameters,
                               this.newJob.server_name, this.newJob.mode, !!this.newJob.force]);
      },
      amReady() { return this.am.applied && this.am.applied === this.amSignature() && !this.amInvalid(); },
      amTotal() { return SWEEP.reduce((n, s) => n * this.amCount(s.key), 1); },
      amToRun() { return this.am.points.filter((p) => p.action !== 'skip').length; },
      amRawPoints() {
        let pts = [{}];
        for (const s of SWEEP) pts = pts.flatMap((p) => this.amValues(s.key).map((v) => ({ ...p, [s.key]: v })));
        return pts;
      },
      amForm() {
        const f = new FormData();
        f.append('prefix', this.newJob.case_name);
        f.append('simulation_type', String(this.amSimType()));
        f.append('points', JSON.stringify(this.amRawPoints()));
        f.append('force', this.newJob.force ? 'true' : 'false');
        return f;
      },
      async amApply() {
        this.error = this.amInvalid();
        if (this.error) return;
        this.am.checking = true;
        try {
          const signature = this.amSignature();
          const r = await this.api('/api/jobs/aeromap/preview', { method: 'POST', body: this.amForm() });
          this.am.points = r.plan;
          this.am.applied = signature;
          this.am.previewOpen = true;
        } catch (e) { this.error = e.message; }
        finally { this.am.checking = false; }
      },
      async createJob() {
        if (!this.am.enabled) return orig.createJob.call(this);
        if (!this.amReady()) { this.error = 'Press Apply to review the cases before submitting.'; return; }
        this.error = ''; this.am.busy = true;
        const f = this.amForm();
        f.append('server_name', this.newJob.server_name);
        f.append('mode', this.newJob.mode);
        const baseParams = {};
        for (const k of this.amOtherParams()) baseParams[k] = this.newJob.parameters[k];
        f.append('base_parameters', JSON.stringify(baseParams));
        f.append('note', this.newJob.note || '');
        if (this.newJob.file) f.append('upload', this.newJob.file);
        try {
          const r = await this.api('/api/jobs/aeromap', { method: 'POST', body: f });
          await this.refreshJobs();
          this.addOpen = false;
          this.flash(`Aeromap: ${r.created.length} case(s) created and queued` + (r.skipped.length ? `, ${r.skipped.length} skipped` : ''));
        } catch (e) { this.error = e.message; this.am.applied = ''; }
        finally { this.am.busy = false; }
      },
      typeLabel(job) {
        const t = orig.typeLabel.call(this, job);
        return job.folder ? `${job.folder} · ${t}` : t;
      },

      // ---------------------------------------------------------------- Aeromap plot page
      amPlot: { prefix: 'all', fam: 's', mode: '2d', x: 'rh_mm', y: 'mean_Cla', c: 'pitch', doneOnly: true },
      async selectTab(id) {
        await orig.selectTab.call(this, id);
        if (id === 'aeromap') { await this.loadCases(); this.$nextTick(() => this.drawAeromap()); }
      },
      async loadCases() {
        await orig.loadCases.call(this);
        if (this.tab === 'aeromap') this.$nextTick(() => this.drawAeromap());
      },
      amCases() { return this.cases.filter((c) => c.folder === 'Aeromap' && parseGroup(c.name)); },
      amPrefixes() { return [...new Set(this.amCases().map((c) => parseGroup(c.name).base))].sort(); },
      amVariables() {
        const vars = [
          { id: 'pitch', label: 'Pitch angle (°)' }, { id: 'roll', label: 'Roll angle (°)' },
          { id: 'yaw', label: 'Yaw angle (°)' }, { id: 'rh_mm', label: 'Ride height (mm)' },
          { id: 'v', label: 'Velocity (m/s)' }, { id: 'frh', label: 'FRH est. (mm)' }, { id: 'rrh', label: 'RRH est. (mm)' },
          { id: 'steering', label: 'Steering angle (°)' }, { id: 'corner', label: 'Corner radius' },
        ];
        return vars.concat(this.resultKeys.map((k) => ({ id: k, label: this.humanizeKey(k) + (HALF_CAR_KEYS(k) ? ' (full car)' : '') })));
      },
      amValue(c, id) {
        const p = c.parameters || {}, n = (k) => Number(p[k]);
        const axles = axleHeights(n('ride_height'), n('pitch_angle'));
        const table = { pitch: n('pitch_angle'), roll: n('roll_angle'), yaw: n('yaw_angle'), rh_mm: n('ride_height') * 1000,
                        v: n('free_stream_velocity'), steering: n('steering_angle'), corner: n('corner_radius'),
                        frh: axles.frh, rrh: axles.rrh };
        let v = id in table ? table[id] : Number(c.result ? c.result[id] : NaN);
        if (!(id in table) && HALF_CAR_KEYS(id) && Number(c.simulation_type) === 1) v *= 2; // half car -> full car
        return Number.isFinite(v) ? v : null;
      },
      amRows() {
        return this.amCases().filter((c) => {
          const g = parseGroup(c.name);
          return (this.amPlot.prefix === 'all' || g.base === this.amPlot.prefix) && g.fam === this.amPlot.fam
            && (!this.amPlot.doneOnly || (typeof this.caseStatus === 'function' ? this.caseStatus(c) === 'DONE' : true));
        });
      },
      amLabel(id) { return (this.amVariables().find((v) => v.id === id) || { label: id }).label; },
      drawAeromap() {
        const host = document.getElementById('aeromap-plot');
        if (!host || typeof Plotly === 'undefined') return;
        const P = this.amPlot, three = P.mode === '3d';
        const pts = this.amRows().map((c) => ({ c, x: this.amValue(c, P.x), y: this.amValue(c, P.y), z: three ? this.amValue(c, P.c) : 0 }))
          .filter((p) => p.x !== null && p.y !== null && p.z !== null);
        const fmt = (v) => (Math.abs(v) >= 1e6 ? v.toExponential(3) : Number(v.toFixed(4)));
        const trace = {
          type: 'scatter', mode: 'markers', x: pts.map((p) => p.x), y: pts.map((p) => p.y),
          text: pts.map((p) => `${p.c.name} (${TYPES[p.c.simulation_type] || '?'})<br>${this.amLabel(P.x)}: ${fmt(p.x)}<br>${this.amLabel(P.y)}: ${fmt(p.y)}`
            + (three ? `<br>${this.amLabel(P.c)}: ${fmt(p.z)}` : '')),
          hoverinfo: 'text',
          marker: three ? { size: 11, color: pts.map((p) => p.z), colorscale: 'Viridis', showscale: true,
                            colorbar: { title: { text: this.amLabel(P.c), side: 'right' } }, line: { width: 0 } }
                        : { size: 10, color: '#3f6fd8' },
        };
        // Square plotting area: x and y axes get the same drawn length. The colorbar (3D) sits in the right margin.
        const W = host.clientWidth, H = host.clientHeight, l = 76, t = 24, b = 64, rMin = three ? 120 : 30;
        const side = Math.max(120, Math.min(W - l - rMin, H - t - b));
        if (!this._amResize && typeof ResizeObserver !== 'undefined') {
          let last = '';
          this._amResize = new ResizeObserver(() => {
            const key = `${host.clientWidth}x${host.clientHeight}`;
            if (key !== last) { last = key; this.drawAeromap(); }
          });
          this._amResize.observe(host);
        }
        Plotly.react(host, [trace], {
          width: W, height: H, autosize: false,
          margin: { l, t, b: Math.max(b, H - t - side), r: Math.max(rMin, W - l - side), pad: 0 },
          paper_bgcolor: '#ffffff', plot_bgcolor: '#ffffff',
          xaxis: { title: { text: this.amLabel(P.x) }, zeroline: false, gridcolor: '#e6e6e6' },
          yaxis: { title: { text: this.amLabel(P.y) }, zeroline: false, gridcolor: '#e6e6e6' },
          annotations: pts.length ? [] : [{ text: 'No Aeromap results for this selection yet', showarrow: false,
                                             xref: 'paper', yref: 'paper', x: 0.5, y: 0.5, font: { size: 16, color: '#666' } }],
        }, { responsive: false, displaylogo: false });
      },
    });
  };
})();
