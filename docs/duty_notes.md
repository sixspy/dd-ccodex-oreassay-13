# 当班说明册 · oreassay-13（海关桩假绿案）

- 案签：海关桩假绿案
- 编号：oreassay-13
- 主链路：海关舱单空桩不得伪装已放行
- 挂靠：其它垂类行业 · 子方向：发运证线交割
- 复现起笔：`customs_manifest_bridge` stub 仍 ship ok —— 海关舱单桩未对接（调用一律 501），发运却放行绿。

## 主链路口径

海关舱单桩未就绪（`stub_states.status != 'ready'`）时：

1. `POST /api/ship/release` 整笔拒写回滚（409「海关舱单空桩未就绪，不得伪装放行」），发运正式册 `ship_releases` 禁增舱单，矿批态不得翻 `released`；
2. 总览不得映假绿：`customs_ready=false`、`ship_gate=blocked:customs_stub`，桩未就绪时正式册上的放行一律记 `mirage_releases`（假绿）；
3. 空桩态与放行册联剔跨表对账：`GET /api/audit/stub-reconcile`（stub_states × ship_releases × lock_events），桩未就绪而册有放行即 `ok=false`；
4. 桩态须与发运队列联检：矿批台账每行带 `customs_ready` / `ship_gate`，桩未就绪全量禁放行；
5. customs 桩 idle 不得绑船；桩服务禁止假绿，空桩页两次读桩态一致，禁闪烁代对接；试调探针仍 501 并留桩日志（`stub.probe`），交班附桩日志。

## 取舍（另起段）

甲路径：空桩放行整笔拒写回滚，发运正式册禁增舱单。
乙路径：放行意图只落影子舱单草案，正式发运区零改，待桩就绪后原子升正。
本案取甲舍乙：舱单桩放行正确性口径两边不得混用，正式册只有「就绪后真放行」一种来源，
不设影子舱单草案，避免草案被误当正式放行映绿。桩就绪核对由 admin 登记
（`POST /api/stubs/customs_manifest_bridge/ready`，交班可 `reset` 回退），
登记留 `stub.ready` 审计；submit 真桥落地前仍一律 501。

## 并发争用

占位键「舱单桩互斥」（`MANIFEST_MUTEX_KEY`）：放行写路径 `BEGIN IMMEDIATE` 起临界段，
`try_acquire` 抢锁；双抢只一胜，败方 409、零正式改，争用痕单列于
`lock_events(action='contend')` 并在 `stub-reconcile.contend_events` 可核。
双会话压锁脚本：`scripts/race_customs_stub_ship.py`（空桩闸 + 互斥两段）。

## 改动按岗

- 空桩服务 `stubs_svc`：桩态入 `stub_states` 表直读，就绪/回退登记，探针桩日志；
- 发运服务 `ship_svc`：空桩闸 + 舱单桩互斥 + 已放行矿批禁重复放行；
- 审计服务 `audit_svc`：`/api/audit/stub-reconcile` 跨表对账；
- 总览服务 `dashboard_svc`：海关舱单桥就绪态、发运闸门、假绿计数；
- 矿批服务 `lots_svc`：台账联检 `customs_ready` / `ship_gate`；
- 前端：总览页（闸门横幅与假绿卡）、矿批页（海关桩列与禁放行横幅）。

## 红绿印记

落红三件（先红后改，禁口头红）：

- `tests/feat_customs_stub_write.py` —— 失败测甲：空桩仍 release ship 正式 → 409 整笔拒写回滚；
- `tests/feat_customs_stub_mirage.py` —— 失败测乙：总览把空桩当已对接齐套假绿 → 亮明未就绪并记假绿；
- `tests/feat_customs_stub_race.py` —— 争用失败测：双抢「舱单桩互斥」无锁双成 → 恰一胜一败。

收口：空桩不得正式放行；败方零正式改。

收工印记·寅
