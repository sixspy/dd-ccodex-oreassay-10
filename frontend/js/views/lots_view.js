window.OALots = {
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
      try { this.rows = await OAApi.lots(); this.err = ""; }
      catch (e) { this.err = e.message; }
      finally { this.loading = false; }
    },
    rowClass(row) {
      const s = row.status;
      if (s === "released") return "row-ok";
      if (s === "open") return "row-warn";
      if (s === "closed") return "row-bad";
      return "";
    }
  },
  template: `
  <div class="view-lots">
    <div class="view-head">
      <h2 class="section-title">矿批台账 · 封样双栏计数</h2>
      <input class="filter-input" v-model="filter" placeholder="筛选关键字…" />
    </div>
    <div class="msg err" v-if="err">{{ err }}</div>
    <p class="hint" v-if="loading">加载中…</p>
    <div class="table-wrap" v-else>
      <table class="data-table">
        <thead><tr><th>code</th><th>mine_name</th><th>ore_kind</th><th>gross_tonnes</th><th>status</th><th>已封样(带时刻)</th><th>缺时刻异常</th></tr></thead>
        <tbody>
          <tr v-for="row in filtered" :key="row.id" :class="rowClass(row)">
            <td>{{ row.code }}</td>
            <td>{{ row.mine_name }}</td>
            <td>{{ row.ore_kind }}</td>
            <td>{{ row.gross_tonnes }}</td>
            <td>{{ row.status }}</td>
            <td><span class="seal-ok">{{ row.sealed_ok || 0 }}</span></td>
            <td><span :class="row.sealed_missing_ts ? 'seal-bad' : 'muted-cell'">{{ row.sealed_missing_ts || 0 }}</span></td>
          </tr>
        </tbody>
      </table>
      <p class="foot" v-if="!filtered.length">暂无记录。</p>
      <p class="foot">共 {{ filtered.length }} 条 · 接口 /api/lots · 已封样只认 sealed 且 sealed_at 非空，缺时刻视同未封</p>
    </div>
    <section class="panel help">
      <h3>封条时刻口径</h3>
      <p>「已封样(带时刻)」= status sealed 且 sealed_at 非空；「缺时刻异常」单列，不计入已封齐套。</p>
      <p>封样必须写 sealed_at 时刻，禁止总览把无时刻封样当成已封闪绿。</p>
    </section>
  </div>`
};
