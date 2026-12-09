# V2.2 Technical Observatory · 前端验收

基线：f268964127298aa07aabd7973286f04e6d76c1d4。完成本地代码、构建与预览，未推送、未部署。附件提供的是 ECharts 主题，不是全量事实库。main 与当前打开的 PR 未发现 V2.1 全量核验产物；本次没有使用密钥或发起模型请求。

## 页面与数据摘要

| 页面 | 交付 | 本次实际覆盖 |
|---|---|---|
| 首页 / Catalog | 五入口、可见时加载 KPI、可选 ReleaseUnit 分组；原搜索、筛选、Compare 保留 | 当前 Catalog 381 条发布，377 条有文档；已文档化列表分组后 325 个单元 |
| Timeline | 默认原浏览方式；按固定归并身份折叠，归并表与 Catalog 哈希不符时保留原记录 | 388 个原始时间轴事件（含后续事件），分组后 327 个 ReleaseUnit |
| Overview & Matrix | 披露热图、参数对数散点、采纳/消融对比；归并和原始行口径切换，并保留数据表 | 冻结 Atlas：325 个 ReleaseUnit、379 条原始行、24 条已核验引文；总参 2 个单元、激活参 1 个单元、无兼容的已核验上下文 |
| Concept Star-Map | 固定 SVG 坐标、季度播放、分层与筛选、键盘浏览、1-hop 抽屉、原文定位 | 默认 8 个证据关联概念、8 个单元和 14 条 Layer 2 边；历史切片是描述性投影，不是当时可知的回测 |
| Research Radar | 四区四环、目标和窗口切换、驱动因子、论文链接、双轴轨线、研究缺口与假设库 | 使用原 Phase 6 有界样本；无依据的技术不入环，release-note 提及不等于框架支持，不显示预测概率 |
| Technical Briefs | 两份配置驱动专题，设计矩阵、采纳与转化图、评测热图、实验台账及问题列表 | Inference：31 个相关概念、2 个单元有核验事实、3 条核验引文；Agentic：19 个概念、4 个单元有核验事实、5 条核验引文。发布者实验台账不计入图谱事实 |
| Source Corpus | 按模型、机构、披露级别、引文覆盖筛选；可展开原文、页码和链接 | 354 个规范文档记录（含占位），10 个文档有已核验引文 |

分开显示八小时 Fast Track 的 Catalog/分组、Evidence Atlas 和 Phase 6 信号日期。旧 PDF 共现、历史证据和旧专题实验入口仍可访问，但不再是默认视图。未披露、未核验、正式采用、消融拒绝不是同一个状态。

## 改动清单

- scripts/observatory_views.py 统一五入口、挂载和公共资源；生成器保留定时更新、归档引用和状态栏。
- docs/observatory/assets/ 复用附件主题统一四领域和立场色；固定本地 ECharts 5.6.0，以 SVG 绘制，附 Apache LICENSE/NOTICE。ECharts 仅在绘图路由加载。
- analytics/operations/fast_track.py 导出和 Catalog 哈希绑定的精简归并表。未启用新计划任务、未改变现有调度。
- 测试覆盖导航、JSON 和引用契约、凭据模式扫描、分组失效回退和七页巡检。

## 验收

- ruff check；pytest -q：349 通过、1 跳过。
- node --test .github/actions/wait-pages-artifact/test.cjs tests/test_pdf_links.cjs：11 通过。
- python scripts/report_catalog.py build / check；python scripts/report_observatory_publish.py strict；python -m analytics.publish_atlas --check；python -m analytics.signals.build_signal_layer --check：通过。
- node tests/observatory_v22_browser.cjs：Chromium 320 / 390 / 1440 px，每个宽度巡检七页；Overview 3、Star-Map 1、Radar 2、Briefs 5 个非空 SVG。零本地 HTTP/JSON 错误、JS 错误或页面横向溢出。离线验收只隔离了既有远程字体 CSS 请求，数据和图表脚本均真实加载。
- 本轮没有全量图谱的新快照，不能用 UI 验收替代 V2.1 数据验收。待新的核验快照可用，使用现有生成与发布流程接入。

## 打开预览

解压后进入目录运行 `python3 -m http.server 8000`，访问 `http://localhost:8000/site/`。不要通过 file:// 双击页面，静态 JSON 需由 HTTP 加载。
在已检出上述基线的仓库内，运行 `git apply --check /path/to/v22.patch`，然后按需运行 `git apply /path/to/v22.patch`。
