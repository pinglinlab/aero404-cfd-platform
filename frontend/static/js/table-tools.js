// Table tools: Job Session / Case List filters, Case List By + Status, select-all, Excel export,
// and readable formatting for diverged values. Wraps platform() like liquid-platform.js does.
(function () {
  // ---------------------------------------------------------------- minimal .xlsx writer
  const enc = new TextEncoder();
  const CRC = (() => {
    const t = new Uint32Array(256);
    for (let n = 0; n < 256; n++) { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320 ^ (c >>> 1) : c >>> 1; t[n] = c >>> 0; }
    return t;
  })();
  const crc32 = (b) => { let c = 0xFFFFFFFF; for (let i = 0; i < b.length; i++) c = CRC[(c ^ b[i]) & 255] ^ (c >>> 8); return (c ^ 0xFFFFFFFF) >>> 0; };
  const xml = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]))
    .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/g, '');
  const colName = (i) => { let s = ''; i += 1; while (i > 0) { const m = (i - 1) % 26; s = String.fromCharCode(65 + m) + s; i = Math.floor((i - 1) / 26); } return s; };

  function zip(files) { // [{name, data:Uint8Array}] -> Uint8Array, stored (no compression)
    const parts = [], central = []; let offset = 0;
    const u16 = (v) => [v & 255, (v >>> 8) & 255];
    const u32 = (v) => [v & 255, (v >>> 8) & 255, (v >>> 16) & 255, (v >>> 24) & 255];
    for (const f of files) {
      const name = enc.encode(f.name), crc = crc32(f.data), size = f.data.length;
      const common = [...u16(20), ...u16(0x0800), ...u16(0), ...u16(0), ...u16(0x21), ...u32(crc), ...u32(size), ...u32(size), ...u16(name.length), ...u16(0)];
      const local = new Uint8Array([...u32(0x04034b50), ...common]);
      parts.push(local, name, f.data);
      central.push(new Uint8Array([...u32(0x02014b50), ...u16(20), ...common, ...u16(0), ...u16(0), ...u16(0), ...u32(0), ...u32(offset)]), name);
      offset += local.length + name.length + size;
    }
    const cdSize = central.reduce((s, p) => s + p.length, 0);
    const end = new Uint8Array([...u32(0x06054b50), ...u16(0), ...u16(0), ...u16(files.length), ...u16(files.length), ...u32(cdSize), ...u32(offset), ...u16(0)]);
    const all = [...parts, ...central, end], out = new Uint8Array(all.reduce((s, p) => s + p.length, 0));
    let p = 0; for (const a of all) { out.set(a, p); p += a.length; }
    return out;
  }

  function buildXlsx(rows, sheetName) { // rows[0] is the header; numbers stay numeric
    const body = rows.map((row, r) => `<row r="${r + 1}">` + row.map((v, c) => {
      const ref = colName(c) + (r + 1), style = r === 0 ? ' s="1"' : '';
      if (typeof v === 'number' && Number.isFinite(v)) return `<c r="${ref}"${style}><v>${v}</v></c>`;
      if (v === null || v === undefined || v === '') return '';
      return `<c r="${ref}" t="inlineStr"${style}><is><t xml:space="preserve">${xml(v)}</t></is></c>`;
    }).join('') + '</row>').join('');
    const files = {
      '[Content_Types].xml': '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>',
      '_rels/.rels': '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
      'xl/workbook.xml': `<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="${xml(sheetName).slice(0, 31)}" sheetId="1" r:id="rId1"/></sheets></workbook>`,
      'xl/_rels/workbook.xml.rels': '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>',
      'xl/styles.xml': '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>',
      'xl/worksheets/sheet1.xml': `<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><sheetData>${body}</sheetData></worksheet>`,
    };
    return zip(Object.entries(files).map(([name, s]) => ({ name, data: enc.encode(s) })));
  }

  // ---------------------------------------------------------------- number formatting
  function formatValue(v) {
    if (v === undefined || v === null || v === '') return '—';
    const s = String(v).trim();
    if (/^[+-]?nan$/i.test(s)) return 'NaN';
    const n = Number(s);
    if (Number.isNaN(n)) return s;
    if (!Number.isFinite(n)) return n > 0 ? '+Inf' : '-Inf';
    return Math.abs(n) >= 1e6 ? n.toExponential(4) : n.toFixed(4);
  }
  function excelValue(v) {
    if (v === undefined || v === null || v === '') return '';
    const n = Number(String(v).trim());
    return Number.isFinite(n) ? n : String(v);
  }

  window.aeroTableTools = { buildXlsx, formatValue, excelValue };
  if (typeof window.platform !== 'function') return;

  // ---------------------------------------------------------------- platform adapter
  const base = window.platform;
  window.platform = function () {
    const app = base();
    const origJobsSorted = app.jobsSorted;
    return Object.assign(app, {
      jobStatusFilter: 'all', jobByFilter: 'all',
      caseStatusFilter: 'all', caseByFilter: 'all',

      formatResultValue(v) { return formatValue(v); },

      // ---------- Job Session filters
      jobFilterUsers() { return [...new Set(this.jobs.map((j) => j.added_by).filter(Boolean))].sort((a, b) => a.localeCompare(b)); },
      jobsFiltered() {
        return this.jobs.filter((j) => (this.jobStatusFilter === 'all' || j.status === this.jobStatusFilter)
          && (this.jobByFilter === 'all' || j.added_by === this.jobByFilter));
      },
      jobsSorted() {
        const keep = new Set(this.jobsFiltered().map((j) => j.id));
        return origJobsSorted.call(this).filter((j) => keep.has(j.id));
      },
      jobTotalPages() {
        if (this.jobPageSize === 'all') return 1;
        return Math.max(1, Math.ceil(this.jobsFiltered().length / this.jobPageSize));
      },
      jobFilterChanged() { this.jobPage = 1; },
      jobFilterActive() { return this.jobStatusFilter !== 'all' || this.jobByFilter !== 'all'; },

      // ---------- Case List: By + Status from the latest job record of the same case
      caseJob(c) {
        let best = null;
        for (const j of this.jobs) {
          if (j.case_name !== c.name || Number(j.simulation_type) !== Number(c.simulation_type)) continue;
          if (!best || j.created_at > best.created_at) best = j;
        }
        return best;
      },
      caseBy(c) { const j = this.caseJob(c); return j ? j.added_by : ''; },
      caseStatus(c) { const j = this.caseJob(c); return j ? j.status : ''; },
      caseFilterUsers() { return [...new Set(this.cases.map((c) => this.caseBy(c)).filter(Boolean))].sort((a, b) => a.localeCompare(b)); },
      caseFilterActive() { return this.caseStatusFilter !== 'all' || this.caseByFilter !== 'all'; },
      filteredCases() {
        return this.cases.filter((c) => (this.caseFolderFilter === 'all' || c.folder === this.caseFolderFilter)
          && (this.caseStatusFilter === 'all' || this.caseStatus(c) === this.caseStatusFilter)
          && (this.caseByFilter === 'all' || this.caseBy(c) === this.caseByFilter));
      },
      sortedCases() {
        const key = this.sortKey, dir = this.sortDir;
        const value = (c) => {
          if (key === 'name') return c.name;
          if (key === 'folder') return c.folder;
          if (key === 'by') return this.caseBy(c);
          if (key === 'status') return this.caseStatus(c);
          return c.result ? c.result[key] : undefined;
        };
        return [...this.filteredCases()].sort((a, b) => {
          const av = value(a), bv = value(b), an = Number(av), bn = Number(bv);
          const cmp = Number.isFinite(an) && Number.isFinite(bn) ? an - bn : String(av ?? '').localeCompare(String(bv ?? ''));
          return cmp * dir;
        });
      },

      // ---------- select all (current filters) and export
      allFilteredSelected() {
        const keys = this.filteredCases().map((c) => this.caseKey(c));
        return keys.length > 0 && keys.every((k) => this.selected.includes(k));
      },
      toggleSelectAll() {
        const keys = this.filteredCases().map((c) => this.caseKey(c));
        if (this.allFilteredSelected()) this.selected = this.selected.filter((k) => !keys.includes(k));
        else this.selected = [...new Set([...this.selected, ...keys])];
      },
      exportSelectedCases() {
        const chosen = this.sortedCases().filter((c) => this.selected.includes(this.caseKey(c)));
        if (!chosen.length) return;
        const header = ['Case Name', 'Type', 'By', 'Status', ...this.resultKeys.map((k) => this.humanizeKey(k))];
        const rows = [header, ...chosen.map((c) => [c.name, c.folder, this.caseBy(c), this.caseStatus(c),
          ...this.resultKeys.map((k) => excelValue(c.result ? c.result[k] : undefined))])];
        const stamp = new Date(), pad = (n) => String(n).padStart(2, '0');
        const name = `case_list_${stamp.getFullYear()}${pad(stamp.getMonth() + 1)}${pad(stamp.getDate())}_${pad(stamp.getHours())}${pad(stamp.getMinutes())}.xlsx`;
        const blob = new Blob([buildXlsx(rows, 'Case List')], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
        const url = URL.createObjectURL(blob), a = document.createElement('a');
        a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      },
    });
  };
})();
