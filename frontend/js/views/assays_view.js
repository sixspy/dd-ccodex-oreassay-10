window.OAAssays = {
  props: ["refreshKey"],
  data() { return { rows: [], err: "", loading: false, filter: "" }; },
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
      try { this.rows = await OAApi.assays(); this.err = ""; }
      catch (e) { this.err = e.message; }
      finally { this.loading = false; }
    },
    // 化验单自身状态着色；封样缺时刻另以封条时刻列挂异常，不靠状态闪绿
    rowClass(row) {
      const s = row.status;
      if (s === "completed") return "row-ok";
      if (s === "running") return "row-warn";
      if (s === "void") return "row-bad";
      return "";
    },
    fmtTs(ts) { return ts ? new Date(ts * 1000).toLocaleString("zh-CN") : ""; },
    sealState(row) {
      if (row.sample_status === "sealed" && !row.sample_sealed_at) return { text: "sealed 缺时刻·视同未封", cls: "seal-bad" };
      if (row.sample_status === "shadow_sealed") return { text: "影子草案·待签时刻", cls: "seal-shadow" };
      if (row.sample_status === "sealed") return { text: this.fmtTs(row.sample_sealed_at), cls: "seal-ok" };
      return { text: row.sample_status || "—", cls: "muted-cell" };
    }
  },
  template: `
  <div class="view-assays">
    <div class="view-head">
      <h2 class="section-title">化验台账 · 封条时刻联栏</h2>
      <input class="filter-input" v-model="filter" placeholder="筛选关键字…" />
    </div>
    <div class="msg err" v-if="err">{{ err }}</div>
    <p class="hint" v-if="loading">加载中…</p>
    <div class="table-wrap" v-else>
      <table class="data-table">
        <thead><tr><th>code</th><th>sample_code</th><th>化验单 status</th><th>封条态/时刻戳</th><th>cu_pct</th><th>fe_pct</th></tr></thead>
        <tbody>
          <tr v-for="row in filtered" :key="row.id" :class="rowClass(row)">
            <td>{{ row.code }}</td>
            <td>{{ row.sample_code }}</td>
            <td>{{ row.status }}</td>
            <td><span :class="sealState(row).cls">{{ sealState(row).text }}</span></td>
            <td>{{ row.cu_pct }}</td>
            <td>{{ row.fe_pct }}</td>
          </tr>
        </tbody>
      </table>
      <p class="foot" v-if="!filtered.length">暂无记录。</p>
      <p class="foot">共 {{ filtered.length }} 条 · 接口 /api/assays · sealed 必带 sealed_at，缺时刻视同未封</p>
    </div>
    <section class="panel help">
      <h3>交班附时刻校验表</h3>
      <p>每单化验须联查样品封条态与 sealed_at：只核 sealed_at 非空，禁止空时刻齐套。</p>
      <p>封样=状态+时刻双栏；缺时刻封样不得作为已封依据出具正式品位证。</p>
    </section>
  </div>`
};
