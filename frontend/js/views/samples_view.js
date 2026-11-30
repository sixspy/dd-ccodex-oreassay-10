window.OASamples = {
  props: ["refreshKey"],
  data() { return { rows: [], err: "", loading: false, filter: "", audit: null }; },
  computed: {
    filtered() {
      const q = this.filter.trim().toLowerCase();
      if (!q) return this.rows;
      return this.rows.filter((r) => JSON.stringify(r).toLowerCase().includes(q));
    }
  },
  watch: { refreshKey() { this.load(); } },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      this.loading = true;
      try {
        this.rows = await OAApi.samples();
        this.audit = await OAApi.sealTimestampAudit();
        this.err = "";
      } catch (e) { this.err = e.message; }
      finally { this.loading = false; }
    },
    // 封条时刻正确性口径：sealed 缺 sealed_at 视同未封，禁止闪绿
    rowClass(row) {
      const s = row.status;
      if (s === "sealed") return row.sealed_at ? "row-ok" : "row-bad";
      if (s === "shadow_sealed") return "row-warn";
      if (s === "locked" || s === "posted" || s === "released") return "row-ok";
      if (s === "draft" || s === "open" || s === "running") return "row-warn";
      if (s === "rejected" || s === "voided") return "row-bad";
      return "";
    },
    fmtTs(ts) { return ts ? new Date(ts * 1000).toLocaleString("zh-CN") : ""; },
    sealCell(row) {
      if (row.status === "sealed" && !row.sealed_at) return { text: "缺时刻戳·视同未封", cls: "seal-bad" };
      if (row.status === "shadow_sealed") return { text: "影子草案·待签时刻", cls: "seal-shadow" };
      if (!row.sealed_at) return { text: "—", cls: "muted-cell" };
      return { text: this.fmtTs(row.sealed_at), cls: "seal-ok" };
    }
  },
  template: `
  <div class="view-samples">
    <div class="view-head">
      <h2 class="section-title">封样台账 · 状态与时刻双栏</h2>
      <input class="filter-input" v-model="filter" placeholder="筛选关键字…" />
    </div>
    <div class="msg err" v-if="err">{{ err }}</div>
    <div class="panel seal-audit" v-if="audit">
      <h3>封条时刻稽核（只核 sealed 时刻戳）</h3>
      <p class="muted">规则：{{ audit.rule }} · 异常 <b :class="audit.count ? 'seal-bad' : 'seal-ok'">{{ audit.count }}</b> 笔</p>
      <p class="muted" v-if="!audit.count">当前无 sealed 缺时刻封样，封条态与时刻戳齐套。</p>
      <ul class="audit-list" v-if="audit.count">
        <li v-for="it in audit.items" :key="it.id" class="seal-bad">{{ it.code }}：sealed 但 sealed_at 为空，缺时刻视同未封</li>
      </ul>
    </div>
    <p class="hint" v-if="loading">加载中…</p>
    <div class="table-wrap" v-else>
      <table class="data-table">
        <thead><tr><th>code</th><th>lot_code</th><th>status 封条态</th><th>sealed_at 时刻戳</th><th>weight_kg</th><th>sealed_by</th></tr></thead>
        <tbody>
          <tr v-for="row in filtered" :key="row.id" :class="rowClass(row)">
            <td>{{ row.code }}</td>
            <td>{{ row.lot_code }}</td>
            <td><span class="badge" :class="row.status === 'sealed' && !row.sealed_at ? 'badge-bad' : (row.status === 'shadow_sealed' ? 'badge-shadow' : '')">{{ row.status }}</span></td>
            <td><span :class="sealCell(row).cls">{{ sealCell(row).text }}</span></td>
            <td>{{ row.weight_kg }}</td>
            <td>{{ row.sealed_by || "—" }}</td>
          </tr>
        </tbody>
      </table>
      <p class="foot" v-if="!filtered.length">暂无记录。</p>
      <p class="foot">共 {{ filtered.length }} 条 · 接口 /api/samples · 封样=状态+时刻双栏，禁无时刻标 sealed</p>
    </div>
    <section class="panel help">
      <h3>当班说明册 · 封条时刻</h3>
      <p>封样必须写 sealed_at 时刻：status 与 sealed_at 同事务双写，样管禁止只改 status。</p>
      <p>缺时刻视同未封：sealed 无戳不进正式封样区、不出正式品位证、总览不计已封。</p>
      <p>封样意图可先落 shadow_sealed 影子草案，班长签时刻后原子升正；甲乙两路口径不得混用。</p>
    </section>
  </div>`
};
