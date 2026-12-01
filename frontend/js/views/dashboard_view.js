window.OADashboard = {
  props: ["refreshKey"],
  data() { return { d: null, err: "" }; },
  watch: { refreshKey() { this.load(); } },
  async mounted() { await this.load(); },
  methods: {
    async load() {
      try { this.d = await OAApi.dashboard(); this.err = ""; }
      catch (e) { this.err = e.message; }
    }
  },
  template: `
  <div class="view-dashboard">
    <h2 class="section-title">化验交割总览</h2>
    <div class="msg err" v-if="err">{{ err }}</div>
    <div class="msg err" v-if="d && d.customs_manifest_bridge && !d.customs_manifest_bridge.ready">
      海关舱单空桩未就绪：发运闸门关闭，空桩不得伪装已放行；
      正式册既有放行 {{ d.mirage_releases }} 笔记为假绿，待跨表对账（/api/audit/stub-reconcile）。
    </div>
    <div class="grid-cards" v-if="d">
      <div class="stat" v-for="(v,k) in statMap" :key="k"><div class="k">{{ k }}</div><div class="v">{{ v }}</div></div>
    </div>
    <div class="panel" v-if="d">
      <h3>业务骨架</h3>
      <p>{{ d.skeleton }}</p>
      <h3>H3 备择写路径</h3>
      <ul><li v-for="(h,i) in d.h3_candidates" :key="i">{{ h }}</li></ul>
      <h3>矿批状态分布</h3>
      <div class="grid-cards">
        <div class="stat" v-for="(v,k) in d.lots_by_status" :key="k">
          <div class="k">{{ k }}</div><div class="v">{{ v }}</div>
        </div>
      </div>
    </div>
  </div>`,
  computed: {
    statMap() {
      if (!this.d) return {};
      const d = this.d;
      const customs = d.customs_manifest_bridge || {};
      return {
        "矿山": d.mines,
        "矿批": d.ore_lots,
        "已封样": d.samples_sealed,
        "待封样": d.samples_draft,
        "正式证": d.official_grade_certs,
        "扣湿锁定": d.moisture_locked,
        "交割回写": d.settle_posted,
        "发运放行": d.ship_released,
        "海关舱单桥": customs.ready ? "就绪" : "空桩未就绪",
        "发运闸门": d.ship_gate === "open" ? "开" : "关·桩未就绪",
        "假绿放行": d.mirage_releases,
        "在检批次": d.assay_running,
        "开放退样": d.open_rejects,
        "化验台": d.lab_benches,
      };
    },
  },
};
