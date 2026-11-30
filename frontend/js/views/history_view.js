window.OAHistory = {
  props: ["refreshKey"],
  data() { return { timeline: null, reconcile: null, err: "", tab: "changes" }; },
  watch: { refreshKey() { this.load(); } },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      try {
        this.timeline = await OAApi.timeline();
        this.reconcile = await OAApi.sealTimestampReconcile();
        this.err = "";
      } catch (e) { this.err = e.message; }
    },
    fmtTs(ts) {
      if (!ts) return "—";
      const n = Number(ts);
      return Number.isFinite(n) ? new Date(n * 1000).toLocaleString("zh-CN") : ts;
    }
  },
  template: `
  <div class="view-history">
    <h2 class="section-title">变更与审计时间线 · 封条时刻沿革</h2>
    <div class="msg err" v-if="err">{{ err }}</div>
    <div class="tabs" v-if="timeline">
      <button type="button" :class="{'active': tab==='changes'}" @click="tab='changes'">字段变更</button>
      <button type="button" :class="{'active': tab==='audits'}" @click="tab='audits'">审计动作</button>
      <button type="button" :class="{'active': tab==='reconcile'}" @click="tab='reconcile'">封条时刻对账</button>
    </div>
    <table class="data-table" v-show="timeline && tab==='changes'">
      <thead><tr><th>实体</th><th>字段</th><th>旧值</th><th>新值</th><th>操作者</th><th>时间</th></tr></thead>
      <tbody>
        <tr v-for="row in (timeline && timeline.changes) || []" :key="'c'+row.id"
            :class="row.field_name==='sealed_at' ? 'row-ok' : ''">
          <td>{{ row.entity_type }}/{{ row.entity_id }}</td>
          <td><span :class="row.field_name==='sealed_at' ? 'seal-ok' : ''">{{ row.field_name }}</span></td>
          <td>{{ row.old_value }}</td>
          <td>{{ row.field_name==='sealed_at' && row.new_value ? fmtTs(row.new_value) : row.new_value }}</td>
          <td>{{ row.actor }}</td>
          <td>{{ fmtTs(row.created_at) }}</td>
        </tr>
      </tbody>
    </table>
    <table class="data-table" v-show="timeline && tab==='audits'">
      <thead><tr><th>操作者</th><th>动作</th><th>目标</th><th>说明</th><th>时间</th></tr></thead>
      <tbody>
        <tr v-for="row in (timeline && timeline.audits) || []" :key="'a'+row.id">
          <td>{{ row.actor }}</td>
          <td>{{ row.action }}</td>
          <td>{{ row.target }}</td>
          <td>{{ row.detail }}</td>
          <td>{{ fmtTs(row.created_at) }}</td>
        </tr>
      </tbody>
    </table>
    <div v-show="tab==='reconcile' && reconcile">
      <div class="panel seal-audit">
        <h3>封条态与时刻戳双写联查对账</h3>
        <p class="muted">规则：{{ reconcile.rule }} · 异常 <b :class="reconcile.count ? 'seal-bad' : 'seal-ok'">{{ reconcile.count }}</b> 笔</p>
        <p class="muted" v-if="!reconcile.count">全部 sealed 封样均带 sealed_at，状态与时刻双栏齐套。</p>
      </div>
      <table class="data-table" v-if="reconcile.count">
        <thead><tr><th>sample_id</th><th>code</th><th>lot_id</th><th>status</th><th>sealed_at</th><th>异常</th></tr></thead>
        <tbody>
          <tr v-for="it in reconcile.items" :key="it.sample_id" class="row-bad">
            <td>{{ it.sample_id }}</td><td>{{ it.code }}</td><td>{{ it.lot_id }}</td>
            <td>{{ it.status }}</td><td class="seal-bad">空</td><td>{{ it.issue }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>`
};
