# X5 Crop V5 架构

本文是 V5 已确认产品合同、运行流、数值合同和源码 owner 的唯一说明。版本变化见
[CHANGELOG.md](CHANGELOG.md)。V5 尚未发布，公共版本入口见 [README.md](../README.md)。

## 1. 产品定义与输入 authority

X5 Crop 是已知胶片模板的自动对准器，不是通用照片边界检测器。

内容保护对象是输入 TIFF 中已经记录、可见的真实照片内容。被片夹遮挡而未记录的画面不属于恢复目标，
不要求为它重建边界或扩大输出。已可靠识别的片夹区域可以排除；这一权限以材料识别和内缘测量成立为
前提，不能把低纹理、颜色相似或位于 TIFF 外侧本身当作片夹身份。最终输出仍保护原 TIFF 中的可见
内容和人工确认的源内 polygon，使用共同 W/H 的固定裁切框。原始 TIFF 与人工 reference 保持不变。

```text
用户 format + 用户确认 count
→ format 设计先验与 source-level W/H 模板
→ 从整条片带到局部边界的有界对准
→ 合法 placement 竞争
→ 选取一份获准的 placement，或拒绝自动选择
→ selected-only source-space 安全 polygon
→ CandidateGate / DecisionGate
→ 可选 lightweight deskew
→ 整张 source 自动输出或人工检查
```

- Format 始终由用户提供，像素、文件名和片夹容量都不能改写。
- Count 包含中间空白曝光格；不做 blank suppression。
- 省略 count 表示用户确认匹配片夹的默认完整格数。
- 明确 count 表示用户确认实际 slot 数，必须满足 `1 <= count <= holder_full_count`。
- 同一 source SHA 可以建立多个显式 count 的独立 evaluation task；它们复用同一物理边界标注，但
  分别验证对应 slot 解释和输出。Source SHA 只固定 format 与像素身份，不固定 count。
- 同源 count 变体按共享物理 `boundary_pair` 映射真实 Frame。不同 count 可以合法改变 ambiguity 和
  `approved_auto` / `needs_review` 终态，但增加或省略空白、残缺 slot 不得把已有真实 Frame 重定相到
  危险位置。任一自动批准的变体都必须独立满足同一黄金安全合同；Review candidate 的跨 count 分歧只
  作 development diagnostic，不等同危险输出。
- Runtime 不保存 full/partial mode。是否铺满是 placement 选定后的物理事实，不是搜索权限。
- `135-dual` 默认 12 格、每 lane 6 格。其它明确 count 产生
  `unsupported_dual_count` 并进入 review，不猜 lane 分配，不运行自动 placement。
- 任一 slot 不安全时整张 source `needs_review`，不做 slot salvage。

唯一 count 数据流是：

```text
SlotCountRequest
→ matched holder
→ ResolvedSlotCount
→ ResolvedOutputSlots
```

## 2. Format、片夹与尺度

尺寸按照片长轴 × 短轴记录：

| format | 设计 W × H | `G_format` 局部搜索先验 | 默认完整格数 |
|---|---:|---:|---:|
| `135` | 36 × 24 mm | 2 mm | 6 |
| `135-dual` | 每 lane 36 × 24 mm | 2 mm | 12，6/lane |
| `half` | 18 × 24 mm | 1 mm | 12 |
| `xpan` | 65 × 24 mm | 2 mm | 3 |
| `120-645` | 42 × 56 mm | 无 | 4 |
| `120-66` | 56 × 56 mm | 无 | 3 |
| `120-67` | 70 × 56 mm | 无 | 普通片夹 3，短片夹 2 |

片夹扫描区域使用用户登记的物理尺寸，按实际 raster 的长、短轴分别换算 px/mm；它提供有效区域和
format/count 相容性，不提供照片组长轴中心。Profile 匹配容差只用于匹配，不加入已登记尺寸的测量区间。
`CanvasAxisScaleIntervals` 保存同一来源的两轴比例、原 TIFF 轴映射及 `scale_height_over_width` 关联；
当前声明窗口的两轴比例是 point interval。`SourceScanGeometry` 必须保留整份 authority，各轴状态分别
回链自己的比例，跨 lane 合并须具有相同 authority。数值区间相等不能替代来源身份，也不能自行证明比例为 1。
Frame 兼容范围由
`ApertureCompatibilitySpec` 以同一混合物理模型计算，不为 format 或样片保存独立 tolerance：

```text
guard_W = max(0.95 mm, 2.4% × nominal_W)
guard_H = max(0.70 mm, 1.8% × nominal_H)
W compatibility = nominal_W ± guard_W
H compatibility = nominal_H ± guard_H
scale_W = source_long_px / declared_scan_long_mm
scale_H = source_short_px / declared_scan_short_mm
```

W 与 H 使用不同参数，但所有 format 共用公式与 owner。当前数值使用 105 个合格 source、494 个完整
Frame 校准：只接受 `slot_kind=image` 且 START、END、共享 top/bottom 全为 `directly_visible` 的记录，
自然排除 `source_truncated`、`human_width_estimate`、残缺曝光与空 slot；先对每个 source 取中位尺寸，
再按名义轴长分组计算相对名义值的绝对偏差 q95，以最小总 guard 拟合混合式，最后分别向外量化到
0.05 mm 与 0.001 ratio。全部合格 source 都参与统计，超出 q95 guard 的 source 进入 review 诊断，不变成
format 或样片例外。该 development 校准尚未经过 sealed 数据验证，因此不能宣称未见来源泛化；缺少
sealed cohort 本身不阻断首版发布。
校准 producer 逐 Frame 检查上述四边资格；共享上下边任一非直接可见时，该 Frame 不贡献成对 W/H
及比例测量。原 gap／pitch 按各自长轴边资格独立统计，不因共享边缺证而丢弃已成立的长轴事实。

设计 W/H 是跨相机的有界生成先验，不是每台相机共享的绝对片门尺寸。可靠局部角色配对形成后，同一
source 的直接 START/END 可以收紧共同 W，唯一直接 aperture top/bottom pair 可以收紧共同 H。Direct
W/H observation 分别保留自己的 identity；直接可见边界的 native coordinate 始终优先，catalog 或
比例推断都不能把它拉回名义尺寸。相机 aperture 差异与该轴扫描比例差异在像素域可能不可区分，本项目
只保存能够安全证明的 source-level extent 与相关推断。

跨 lane 合并 source 状态时，W/H 两轴分别相交各自已保存的完整 `(scale, normalized extent)` 凸域。
Scale／factor／direct observation 元数据仍取交集或合并身份，但不能用这些元数据重新生成较宽的域，
丢弃此前的推导裁剪或 affine 观测。两个边际范围重叠不证明联合域相容；完整域为空时保持整源 Review。
推导约束在合并后仍不增加 direct observation、角色或 rank；固定尺寸继续取合并后可行顶点重心。
统一裁剪 owner 在每次半平面裁剪后移除完全相同的相邻重复顶点及闭合重复端点；交点恰好落在原顶点时
只占一份几何权重。点域、线段域及二维域使用同一规则，全部不同顶点和完整物理可行域保持，不以距离
容差合并近点。该处理在任何窗口／预算之前执行，不选有利尺寸；工作仍为原顶点数的线性量，返回存储
不超过原裁剪列表，不新增查询、拟合、候选、LP 或资源额度。

`G_format` 只决定首次理论搜索位置，不能单独建立 phase、pitch 或 placement。X5 长图不依赖齿孔。

### 2.1 画幅比例 authority

Format 的 `actual_W / actual_H` 是强物理先验，但不是零不确定性的常量。当前
`ApertureAspectRatioAuthority` 使用各 format 的合格 source-level 中位比例与设计比例形成
`R_raw` 包络。每份人工 Frame 先按已声明扫描区域的两轴比例分别换算 W_mm、H_mm，再计算
`W_mm/H_mm`；不能把像素比当作物理比例后又在运行时重复消费 `scale_H/scale_W`。同一冻结 cohort 的
105 个 source、494 个 Frame 及原资格不变，再把第 2 节两轴混合 guard 传播成各 format 的 `R_guarded`：

```text
W_px = actual_W × scale_W
H_px = actual_H × scale_H
R = actual_W / actual_H
R_gold = (gold_W_px / scale_W) / (gold_H_px / scale_H)
gW = guard_W / nominal_W
gH = guard_H / nominal_H
R_min = R_raw_min × (1 - gW) / (1 + gH)
R_max = R_raw_max × (1 + gW) / (1 - gH)
H_px ∈ W_px × (scale_H / scale_W) / R_guarded
```

`135`、`half`、`120-66` 与 `120-67` 已注册 development calibration；没有合格黄金 observation 的
`xpan`、`120-645` 保持 unavailable，`135-dual` 复用同一 135 Frame 物理定义。不同 format 得到不同
数值，但只能通过上述同一公式复算，不能以统一比例外扩或名义比例零误差换算代替。

| 证据状态 | 结果 |
|---|---|
| direct top/bottom 唯一闭合 H | 保留 native coordinate；direct H 优先 |
| canonical `SourceFrameWidthAuthority` 由任一合法 basis 闭合、共享 scale identity 与 `R_guarded` 均完整 | 产生一份相关 H interval；消费同一 W authority identity，不冒充 direct H，不增加 constraint rank |
| ratio calibration、direct source W 或共享 scale identity 不可用 | `aperture_aspect_ratio_authority_unavailable` |
| ratio 推断与 format H compatibility 不相交 | `aperture_aspect_ratio_physical_prior_conflict` |
| 已支持的 ratio 推断与唯一 direct H 不相交 | `aperture_aspect_ratio_direct_conflict` |

Direct H 存在时优先承担 cross；ratio authority 的 unavailable 或 physical-prior conflict
不会覆盖 direct H。只有一份本来受支持的 ratio interval 与 direct H 真正冲突时才阻断。该 authority
只能消费既有 source W 与共享 scan-scale identity，不读取新 TIFF、不选择 phase/ordinal、不创造双侧都
不可见的 Frame。Report 与 Debug 显示 calibration identity、`R_raw/R_guarded`、`gW/gH`、W provenance、
推导与有效 H interval、是否被 cross 消费、相关性和 typed failure。比例阶段不按成片留边目标提前拒绝
不确定性；完整位置、方向与残差传播后，由固定输出窗口统一检查可见内容包含。

`CrossFit.height_compatibility_px` 是当前 Cross 代表位置与 fixed H 的相容域，即使投影模式为
`COMPLETE_PHYSICAL_INTERVAL`，也不表示已覆盖全部 raw joint 截距与局部 departure。该域不能单独成为
排除另一份 phase 的物理反证；Contact 转授角色之间的偏窄可见 W 也不自行取得完整 aperture W 资格。
物理反证仍须取得成员自身的完整轴度量、原生保护状态和全部 Cross 义务；残缺曝光及缺证保持 Review。

Separator 不复用 aperture compatibility。`G_format` 是理论搜索中心；实际 separator gap 由 material
两侧直接 START/END 与 local advance 拥有。黄金 gap 的局部与跨 source 变化远大于 aperture 轴尺寸，
用名义 gap 周围的对称混合 guard 会同时过窄又接近零下界；后续如需扩大召回，应单独校准非对称的
候选无关搜索 coverage，不改变已观察 gap。用户已登记扫描区域尺寸；±3.5% 是 profile 匹配的软件
默认容差，未登记为独立实测的尺寸误差。各轴 source 比例按本轴声明尺寸换算，与照片 aperture 的变化
分别拥有权限；同一批黄金不能反过来把匹配容差变成物理尺寸误差。`1.1H` enclosing
support、lattice residual 与成片目标分别拥有物理搜索范围、统计残差和产品留边，
不能合并成 aperture tolerance。

## 3. 几何词汇与权限

“outer”不能再表示多个不同对象：

- `CoarseStripSupport`：片带大致位置、搜索 corridor 和局部测量所需的粗方向。它可以来自片夹边、
  胶片材料边、照片边或其它长距离稳定结构，但不能直接决定 crop 或输出 deskew。
- `OuterBoundaryObservation` / `PhotoBoundaryAnchor`：role-free 像素观察与模板绑定后，才可能
  获得 first、last、top 或 bottom 的照片边界权限。
- `CanonicalPlacement`：format、count、phase、pitch、cross 和直接 separator 已证明的有界 local
  advances 共同决定的 source-axis 固定矩形集合。
- `PhotoGroupOuter`：从已选 placement 的 first start 与 last end 推导的长轴范围；不反向参与选位。
- `OutputFootprint`：完整物理需求、固定尺寸请求与源边截断后的实际采样区域；是否可输出由 Gate 另行判断。

这些词汇只映射到一套 current type：`CoarseStripSupport` 保存 role-free aggregate observation，
`OuterBoundaryObservation` 使用 `BoundaryEdgeObservation`，模板绑定后的 `PhotoBoundaryAnchor` 保存在
sequence/cross provenance，`CanonicalPlacement` 使用 `FormatPlacement`。不再建立同义 wrapper。

项目无需把非照片外侧支撑继续分类为 holder edge 或 film edge；两者都只能提供 coarse support，
或在满足完整 enclosing 合同时成为输出边界。同一 raw observation 可以承担多个职责，但 identity
只有一个，不能重复计为独立证据。

Sequence 的坐标身份与证据相关性是两种不同事实。`observation_id` 是 edge-family registration 后唯一
能够表示同一物理坐标的 identity；`evidence_group_id` 只表示多条 edge 共享同一 material/transition
证据，需要在 phase、pitch、W 与 constraint rank 中去重。一个 separator 的左右两侧拥有不同
`observation_id`，但可以共享同一 `evidence_group_id`。相关组不能把两个坐标合并成连续 placement、
生成中间位置或隐藏 runner；缺少相同 `observation_id` 时必须保持离散竞争。

| 两个 role binding | 坐标关系 | 证据关系 | placement 行为 |
|---|---|---|---|
| 相同 `observation_id` | 同一 canonical coordinate | 必然相关 | 可以合并同一连续 placement |
| 不同 `observation_id`、相同 `evidence_group_id` | 两个物理坐标 | 相关，只计一组独立 evidence | 保留离散竞争，不得合并 |
| 不同 `observation_id`、不同 `evidence_group_id` | 两个物理坐标 | 独立 | 保留离散竞争并分别计证据 |

Phase seed 的九位小数几何桶 `(phase, pitch, adjacency relations)` 不能代表观察身份。量化只用于
搜索 identity 和去重；`_PhaseSeed.phase_px/pitch_px` 保留原始浮点参数，hash/equality 仍按原量化值、
required binding 和完整关系定义。相容桶以其中一份原始参数作为确定性代表，不把量化结果回写成物理值。
桶内必要绑定全部相容时
沿用原联合绑定；同一 role 出现不同 observation ID 时，重新遍历同一确定性生成器，只恢复该冲突桶
原本生成的独立 seed，不合成角色组合。几何桶和最终待拟合 seed 都受原 `H × max(6,R)` 上限约束；
任一超限在拟合前返回 typed failure，不输出前缀结果。相容桶不保存全部原始 recipe；桶与最终 seed
同时存活的临时量计入 receipt，后续拟合前释放登记表。
原始参数与几何 key 分离后，每个实际几何桶另预留 16 bytes，key 比较临时量另预留 64 bytes；
它们进入原 seed 峰值及 32 MiB phase 数值 allowance，不增加 hypothesis 或内存上限。

原种子桶完成合并或冲突判定后，普通无已登记邻接的定位尝试可在拟合前检查数值准入。由每个必选原生
锚点、原 W 与 pitch 的完整区间及既有逐角色拟合残差上限，保守推导片夹首末角色及真实源域内侧角色的
可达范围。单格的源域检查保留与可采样区域有交集的可能，多格保留首末真实 TIFF 截断角色。只有片夹和
真实源域两条原准入路径均被证明不可达时才跳过拟合。原始观察、材料关联和几何桶仍完整登记，此处只
排除数值求解无法准入的种子。报告分别记录跳过的种子数和必选角色访问上界，每 pass 至多
`H × max(6,R) × R` 次角色访问，超过即按原 hypothesis 失败处理。临时坐标索引和范围按
`1024 + 128D + 256R` bytes 计入种子峰值，D 为 direct fact 数。

普通 topology 的首末格可共同测试同角色两点 seed，其中一边须有原 cross-height 区域色调为这个角色新增的
方向证据。两边各自须有 intrinsic coordinate basis、原物理直线域和该角色的原登记证据，且至少一边为贯穿
原 trace lattice 的三区域 direct edge。按读序坐标与新增方向索引，在编译 pitch 与原 adjacency prefix 给出的
范围内遍历所有相符的测量代表，相关 evidence group 只支持单份证据。
首末序号由该次 seed 假设，和原有 seed 一起接受完整离散竞争。canonical 差值只供 seed 初始化，候选投影
从两个完整原生区间及完整关系重求同状态 Grid，公共 source pitch 仍由独立材料 lattice 决定。
此路径仅在已有校准 Grid 且当前 pass 未冻结 anchor ceiling 时运行。每次生成遍历两个角色的索引，成对访问至多
原 `H × max(6,R)` 加一次超界检查，超界进入原 hypothesis failure。峰值另预留 `512+128(D+A)` bytes，
D 为原 direct fact 数，A 为新增方向证据数。冲突桶仍最多重放一次同一生成器，原候选及最终预算各自核验。

Normal separator 在至少两个独立高度区域成立时，其实测有序 pair 可以测试既有 required-pair seed，
即使单边 texture hint 与材料角色相反。豁免只属于同一 adjacency 原子绑定的 `END → START` pair；
不修改原 observation 的 `qualified_anchor_roles`，不生成反向角色 singleton seed，也不让 optional
matching 取得该角色。该 pair 仍由原直接角色 ledger 投影；失败的角色保持无权或矛盾，原 Gate 与
best/runner 上限不变，不把材料假说提升为坐标事实。
已合法绑定的 observation 若原角色 hint 为空，沿用原中性 intrinsic coordinate 路径；这里只阻止
显式反向 hint 借 `source_wide_edge | aggregate_union` 自行授权，不为 role-free edge 新开 seed 或 local 入口。
完整假设池只用于 exact required pair；optional pair 匹配及其端点排除集合只消费两端均已合格的
`END → START` pair。某端可测试相反材料角色，不因此失去它原有角色的普通匹配资格。

初次拟合后的去重只删除完全相等的 `_BoundFit`；权限投影后的去重只删除完整 fit 与
`PhaseCandidateAuthorityProjection` 均相等的记录。相同绑定、integer offset、local relation 或相同
rank 不证明联合状态、保护区间、晚期角色走廊或权限来源等价，不能据此保留一份排名较高的代表。
不同记录继续进入既有连续合并与离散选择；该保留不宣称后续解释已穷尽。候选及投影记录数不超过
原 seed 数，完整记录的哈希与索引工作为 `O(HR)`，临时去重索引在生成 tuple 后释放，保留集合按实际
数量进入原有 receipt 与内存上限，不增加拟合或像素查询预算。
同一连续 placement 的完整 fit 相等时，合并直接复用该 fit，residual compatibility 取两者的合取；
不再为相同联合状态重建边际 hull。不同 fit 仍按原连续合并合同核查并构建联合状态。

高支持但残差不相容的候选同样按 `_same_continuous_placement` 核查完整身份。Phase 与 pitch 的边际
区间相交不能隐藏不同 role observation 的反证 runner；保留该 runner 时撤销 winner 并保持歧义，
原 pitch 区间不相交的反证检查继续保留。不因此放宽残差、模板硬区间或候选权限。

全部 projection 已终止而仍有 residual-compatible raw 诊断提案时，首选及既有同类备选顺序不变。
仅当诊断 runner 槽为空，才从其余已生成 terminal records 中按原 rank 补入一个不同连续 identity 的
解释，并携带其原失败 projection。该 pair 始终为 `unresolved`、`winner_basis=None`，不能把终止诊断
变成 eligible 竞争者，也不替换已占用的物理竞争位置；不增加 fit、runner 上限或像素查询。

同一次 registered phase flow 可将最高原 rank 的一份 terminal record 连同原失败 projection 有界携带到
local/topology 与最终 lattice 评估之后。仅当最终为 `unresolved`、best 已定位且 runner 为空时，才将其
原样回填为诊断 runner；不能替换真实竞争、改变原 status/failure/winner 或继承当前 topology、source W
与直接权限。Template 与 registered observation ledger 必须相同；不同 source 的 flow 不共享该临时记录。
该 handoff 不属于第三份 retained/output candidate，消费后即释放；正常报告只在回填后按原 runner schema
显示 fit 和失败 provenance。每 pass 保留记录及其 authority ledger 按 `128R` 数值槽字节计入 peak；
跨 pass 合并只比较至多两份已有失败记录，仍保留一份，不增加拟合、role lookup 或像素查询。
公共报告的序列化与 proof 重读都只包含非私有字段；公开字段集合仍严格相等，缺失、额外字段及
注入私有 handoff 均拒绝。Proof 重读不能恢复内部临时诊断记录。

连续合并可为首选补齐多个局部解释，因此不能把未补全竞争者的当前支持数当作完整支持数。选择 owner
对全部已生成且 eligible 的候选，按连续合并必需的静态身份及 absolute-phase 区间连通分量计算支持上界：
anchor 位置取并集，coverage 取最大值，残差下界为零。首选必须依原明确分离条件压过每个离散竞争者的
上界；不能证明时保留真实竞争者和 `discrete_phase_ambiguous`。静态身份包含 template、lattice basis、
Grid state、integer offset 和 adjacency relations。同一静态组先取全体候选均有绑定的role，按这些role的
observation ID分区；连续合并不能删除或替换该绑定，因此不能跨区借用支持。缺绑定不能单独分区，
以免切断合法补全。每个身份分区再依次按 absolute-phase 及各 role 的完整区间连通分量细分；
同 role 的同 observation ID 先取区间 hull，以保留它们合并后可桥接缺绑定候选的可能性。
分量之间的间隙不能由连续 hull 合并跨越；分区数量不超过候选数。区间排序和索引归约不生成
新 fit、坐标组合或像素查询；
忽略观察冲突只使上界更保守，不赋予任何观察新的权限。临时分量索引计入原内存 receipt。
最终与首选连续的原候选，只有其绑定身份、phase-anchor 用途、coverage 及所有合并区间已被首选
完整包含时才跳过。晚到的缺绑定桥接可能让此前离散候选变成可合并；仍可能互相冲突或扩展保护
范围，必须保留补全竞争检查，不以最终两两连续性冒充闭合。

Edge-family registration 是 `observation_id` 的 owner；`template_phase_observations.py` 只把已登记的
separator material/component 映射成 `evidence_group_id`，并由 `SequenceRoleBinding` 同时保存两种身份。
`template_phase_state.py` 只读取 coordinate identity 判断连续 placement；phase、pitch、W 与 lattice rank
只读取 evidence group 去重。无法满足第一行时，Gate 通过现有 `discrete_phase_ambiguous` 保持 review，
不增加 proximity、residual 或 score 旁路。

## 4. Source-axis placement 与可选 deskew

检测中的 placement 没有角度自由度。每个 lane 独立拥有 phase、pitch、cross offset 和有界 local
advances；全部 aperture frame 的 start/end 与 top/bottom 都沿 source axes。双 lane 只共享相容的
W/H 与 px/mm，不共享检测角度或输出旋转权限。

`SharedStripDirection` 只保留在 cross evidence 内，用来证明局部 fragment 的方向完整、两侧平行或
enclosing support 的同一物理状态；它不是 `FormatPlacement` 属性，不能旋转 frame、改变 phase、
选择 winner、进入 Gate 或拥有 deskew。Role-authorized aperture binding 只能在自己直接采样的 trace
范围内，把短轴 offset 投影到某个 frame center；超出该范围不得外推。投影只移动 fixed-H 的
top/bottom 位置，边界仍与 source axis 平行。

局部 aperture slope、弯曲和逐 trace departure 只扩大 selected placement 的输出保护。只有直接
`ENCLOSING_SUPPORT_PAIR` 因自身就是最终 top/bottom，才在同一联合状态中保留自己的边界 slope。
Sequence 从不提供角度。超过预算就 review，不建立逐帧角度、自由四边形或曲线 detector。

输出 deskew 是与模板无关的 role-free 旁路 observation。只有 `DecisionGate` 已批准输出时，
finalization 才在整条片带的 6–24 个有界稀疏位置读取最外侧暗边；review 不执行这项扫描。两侧分别
稳健拟合，只有 slope、residual 和角度范围相容时才产生角度。它不识别 holder、film 或 photo edge，
不可用或矛盾时返回 typed skip reason 和 `None`，绝不伪造 `0°`。`--deskew auto` 是默认值；
`--deskew off` 不执行这项旁路观测并记录 `user_disabled`。两种模式都不能改变 placement、Gate 或
final status。

Observation 继承 v4.2.8 的数值合同，但保留 V5 的双侧必需与 typed skip：暗像素 `<245`，outer row/
column 支撑至少 1%，outer 长轴至少 100 px；沿长轴约每 350 px 取样，总数限制为 6–24。每条 trace
至少包含 `max(10 px, 5% × short_extent)` 个暗像素；每侧至少 4 点。MAD inlier 容差为
`max(2 px, 3 × MAD)`，最终中位 residual 不超过 `max(3 px, 0.003 × short_extent)`，双侧 slope 差
不超过 `0.006`，可报告观测角绝对值不超过 `2°`。`2°` 只是 measurement plausibility，不授予输出
旋转权限。

## 5. 从整体到局部的模板编译

V5 吸收 v4.2.8 的有效行为，不复制其代码、未经校准且直接决定终态的任意加权分数、把未校准 Grid
当作答案的 fallback，或由临时 content 区域驱动且没有 anchor/coverage 的机械 equal-split。规则间距
本身属于校准 Grid，而不是被禁止的能力：

```text
format/count/holder 编译固定模板、coarse intents 与工作上界
→ 两个 role-free 全片 aggregate query 建立 CoarseStripSupport
→ coarse support 与固定 lattice 生成有限理论窗口
→ 全部精测窗口一次登记、一次读取
→ region/band-first observation 与局部边界拟合
→ residual pattern
→ placement closure
```

`TemplateMeasurementPlan` 在观察结果产生前冻结：

- `TemplateSpec` 与物理单位；
- sequence、separator、top、bottom 和 content query intents；
- phase、role、cross、placement、像素与内存上界。

Coarse pass 对每个 lane 只执行一个长轴和一个短轴 aggregate query，输出保守 interval 和 receipt；
aggregate interval 本身没有角色、ordinal、placement 或输出 deskew authority。长轴 role-free material
hull 只有在输出 slot 数等于该 lane 的片夹容量时才可缩窄 phase 搜索；当输出 slot 只是片夹 slot 的一个
未知连续子集时，hull 不能证明该子集位于哪一段，搜索 interval 必须保留完整 lane。短轴 query 的各条
已注册 trace 若能直接闭合为双侧 track，可以在满足第 8.2 节全部条件时建立 enclosing support；
这份 authority 来自逐 trace 直接观察，不来自 aggregate interval。Long-axis precision 从左右 holder 端
分别投影 format/count 编译的完整且相关的 `W/pitch` 状态，合并为候选无关 role search core；没有
direct coarse observation，或输出 count 只是未知 holder-slot 子集时，使用保守全长窗口。所有计划内的
精测窗口随后一次登记、一次读取；
某个 selected placement 是否真正被覆盖，必须在测量后按第 7 节逐 adjacency 证明，不能从“查询已全部
执行”反推。不能为某个 candidate 重读 TIFF、扩张全图搜索或 winner-specific requery。

同一轴的 trace lattice 只建立一次 normalization baseline，再由理论窗口切出局部测量。长轴使用完整
sequence baseline；top/bottom 共用覆盖 lane work box 完整短轴的 `CROSS_BASELINE`，不再分别用各自
小窗口计算 median/MAD。两组 baseline 都在像素读取前登记；trace、两轴尺度和 lane 必须与窗口一致，
原窗口的 transition ownership、独立区域分母、source-spanning 范围与源边 kernel 可观测性保持不变。
缩小 query 或只保留原采样点不能证明这些权限仍成立。Baseline 不产生任何 transition 或
placement evidence，也不能把源边未观测区域补成背景；它只提供候选无关的共同信号归一化。
峰组 local noise 仍取组外完整信号中位数；只有有限数组中，精确扣除本组零值后，组外严格多数为零时，
可直接返回同一零中位数，避免每峰重复创建整条 trace 的 mask 和 partition。恰好一半为零、非有限数组
与组外为空均保留原统计语义；gradient、secondary、broad 各自计数，不共享统计或更改阈值。
同一原图列、相同 window／gap 与相同位置区间不构成跨 query 的同峰证明。完整域与 corridor 的
组外 local noise、可信峰组和 polarity partition 可能不同；被窗口截去的竞争峰不能视为不存在。
Sharp track 的跨 query 关联只按第 6.4 节完整原峰来源及连续延续合同成立；区间重合、共享 baseline
或原峰对应本身均不授予整条边的连续身份，不能单独转授精测长线或 native broad 的物理约束。
`registered_normalization_revision` 绑定计划与报告身份。开发报告重建登记合同，拒绝基线缺失、额外
边界证据、lane 范围漂移或不完整工作账本；不保留旧小窗口归一化路径。

生产检测保留已编译的 `ExteriorRegionQuery`，但不自动执行尚无生产事实消费者的外侧密集统计。
普通与开发报告保存同一 `not_requested` 计划项，空 sides、零 work 与原 query 身份严格绑定；
`measurement_work.exterior_work=None`，实际 query／completed 数均不包含该未执行项。
`query_unobservable` 仅表示真实执行的查询不可观察，不能代替未请求状态。正式与开发检测共用同一路径，
不因报告详情而补测或改变 Gate。原编译上限、source 分区、scale 与 physical-plan 身份保持，后续准入和
报告重放均从真实零密集前缀计算；释放的额度可能使后续测量完成，不能假定输出逐值保持。

纯 `measure_exterior_region` 保留为显式独立诊断 API。其 `ExteriorRegionQuery` 同时冻结 lane、方向、
尺度、物理计划身份与固定外侧测量带，身份由这些字段的
稳定摘要绑定，可跨进程回读。每侧观察短轴外侧 20% 的全部 5×5 kernel-valid 列，按原生整数像素和
计算区域平均；没有 padding，也不假称源边两列已测。固定 8 灰度码／种子 6 MAD 的连续偏离与同一
平均场上的全列 gradient/tone/texture 弱信号分别保留，弱信号使用现有测量尺度与判据。
`available` 仅表示源侧种子在三个长轴分区均有可观察偏离，不证明片夹身份、照片内缘或方向。
没有偏离的列保留 null；区域事实不生成 transition、Cross binding 或自动输出权限。

显式调用方须按原 lane 像素、坐标和内存上限准入该区域查询；返回账本计入两侧读取、25 像素平均核、
颜色／全源种子比较、连续性扫描、种子统计和弱信号窗口的逻辑样本访问；数组优化不减少登记成本。
25 像素整数和及差值使用 `int16`（和最大为 6375），累积窗口仍使用 `int64`，归一化使用 `float64`。
种子统计保留完整列域与全源极值，颜色偏离、连续性与弱信号在同一个有界列块内消费；不改变 kernel、
判据或逐列结果，也不增加像素查询。
弱信号的浮点场与 median／MAD 临时量按列的完整坐标域连续存储，布尔结果仍使用原 source 坐标视图。
三路输入均为本次新建且调用后丢弃的私有浮点场；在其中保留原减法的有符号偏差，绝对值副本只供
原 MAD 分区，最终直接对有符号场执行原除法与比较。避免重复计算同一减法，不修改借用像素、整数
平均场或差分，也不减少原登记成本或保守缓冲界。
首次命中的 argmax 与首元素共同判定可用性，区分首位置命中和全列无命中，避免第二次完整布尔扫描。
Gradient 的完整绝对偏差域若严格多数不超过向外保守的 `noise_floor / NORMAL_MAD_SCALE`，则原 MAD
缩放必被同一 noise floor 截住，可省去其分区；不能证明时仍计算完整原 MAD。证明的比较与归约各扫描
一次完整弱信号域，由已省去的一次弱 mask 与两次 persistent 可用性扫描覆盖；所有可观察查询均满足
`2 × weak_count ≤ weak_count + 2 × (coordinate_count − persistence + 1)`，不降低阈值或修改样本域。
原逻辑样本访问、逐列结果、全部登记工作及保守内存上界保持；坐标加减沿原浮点顺序原地执行。
连续 gradient／contrast 坐标使用同域只读切片。左右累计窗口的起点域重叠时只计算一次并集窗口，
再取原两段作差；不重叠时分别求差。保留原 `int64` 累计和、转浮点、除窗口及绝对值顺序，完整采样域
和登记成本保持；并集行数少于两倍原窗口数，不增加同时存活缓冲上界。
显式调用返回前释放密集像素缓冲；全部阶段的同时存活数值数组按维度登记保守峰值上界，
运行时核对数组账本，不能只保留卷积阶段的较小内存数。生产报告从普通 source authority 重编译未请求计划，
开发报告再核对同一对象及真实零费用前缀；伪造 prefixes、已完成查询或实际测量状态均拒绝。
独立诊断结果不能回灌本次生产判断，原测量反例与权限边界继续适用。

正常片条在 outer、phase/pitch、separator topology、闭环、content 和输出预算均唯一且相容时停止。
Registered measurement 始终 candidate-independent；每个已唯一绑定的直接 separator 可以在同一次
O(count) 传播中约束自己的 adjacency advance，但不能触发额外像素读取、fit pass、winner-specific
query 或无界 hypothesis。

外侧区域测量不授予材料身份。低纹理、源外侧位置、seed 颜色连续、灰度平坦、强梯度、二维纹理、
同源 separator 颜色或上下同色均不足以证明片夹接触。灰度可能隐藏等亮异色，均值核可能抹去亚核弱内容，
稀疏 trace 不能排除 trace 间的局部内容，逐行重新拟合会吸收真实前沿。固定 RGB 前缀和仿射 seed 外推
已被反例否定；调整阈值、核或颜色尺度不产生独立材料权限。

可重放反例保留在 `Test/gold_analysis/holder_region_20260927/` 的
`chromatic_material_counterexample.json`、`subkernel_weak_counterexample.json`、
`localized_weak_front_counterexample.json`、`native_pattern_synthetic.json`，以及
`Test/gold_analysis/material_identity_gap_20261002/x5_native_rgb_prefix_counterexamples_20261002.json`
和 `human_semantics_followup/archive_manifest.json`。理想强阶跃的窄 gradient 支持也不能覆盖更早的弱前沿，
对应反例为 `Test/gold_analysis/h_gradient_support_20260923/measurement_support_counterexamples.json`。
这些证据只约束测量权限，不改写人工 reference，不将局部研究结果当作当前自动批准。

### 5.1 机制的物理职责

稳定版 `v4.2.8` tag 是下列有效物理作用的历史证据；Runtime 只使用对应的 V5 owner。
清理实现时保留有效观察、修正与保护事实，不恢复无权限的决策方式。

| 机制 | 物理作用与当前 owner | 权限边界 |
|---|---|---|
| 规则位置与 Grid | format/count 给出 W、pitch、ordinal；`template_nominal_grid_authority.py` 闭合相关几何 | 需要校准、anchor 与逐 adjacency coverage；不能按 content 等分或 Grid 自证 |
| separator material | `separator_material.py`、`separator_observations.py` 登记明暗材料与跨高度一致性 | role-free observation，不能单独选择 placement |
| separator 两侧 edge | `SeparatorRelation`、direct role binding 与 source W 决定相邻 END/START 和一次 local advance | 保留 native coordinate，Grid 或 score 不能覆盖 |
| 局部 gap 与整体 cross | `DirectRoleApertureDomainAuthority` 限定 separator 的短轴物理域 | 全部登记支撑须落入同一双侧 aperture；单侧、越域或域坍缩进入 Review |
| outer/cross | coarse strip、broad material 与 outer-frame authority 提供不同极性的 enclosing/phase 线索 | 多个物理解释保留竞争，support 不冒充照片边界 |
| content runs | `content_veto`、adjacency continuity 与 Debug 暴露内容穿越和候选异常 | 只作负向事实，不单独移动或缩放 geometry |
| 候选比较 | hard competition 负责当前选择；第 9.2 节负责离线可用性特征与排序 | 开发分数没有自动批准权限，正式概率权限须独立验证 |
| 局部物理修正 | local relation、source W、aspect authority、source clipping 与 topology owner | 先证明关系与完整保护，selection/Gate 后不再改边或重试拟合 |
| 输出保护 | 整源共同测量，每格按完整物理包络确定成片尺寸 | 留边不掩盖遗漏，不代替 topology 证明 |
| deskew | `output_deskew.py` 与 finalization 整理输出方向 | 有界观察，晚于 Gate，不参与 placement |
| 像素复用与 TIFF 保真 | workspace、registered measurement、`io/tiff.py` 与 output publication | 一次读取、候选无关复用和 readback，不建立平行缓存或 detector |

同一实现涉及多种权限时，按 observation、anchor、local correction、risk feature、veto、protection 与
selection 分别归入对应 owner；名称或曾有效的历史都不能替代当前 authority 证明。

## 6. Observation 与独立证据

Registered measurement 一次生成 role-free、候选无关、数量有界的观察。

### 6.1 `BoundaryEdgeObservation`

保存局部转变的位置区间、方向区间、极性、内外背景关系、空间支持和唯一 observation ID。Raw edge
不知道自己属于哪一格或哪个角色；模板只能在位置与职责相容后绑定它。

同一 retained transition family 的 `physical_position_interval_px` 是完整物理直线集合的约束，
不是粗 discovery corridor，也不能用更窄的 localization 峰替代。`robust_line_fit.py` 以
`L_i <= p + slope * (trace_i - reference) <= U_i` 和原最大可测角构造 `PhysicalLineRegion`，
保留 reference 位置与斜率的联合顶点；单点和线段是合法退化集合，只有空集表示不能直线闭合。
统计 canonical/fit 继续作为拟合代表；full position 必须同时包含原 residual/localization 保护与
该联合集合在 reference 上的完整投影，不能保留某个方向却删除其可行位置。
原 `line_connection_allowance` 不扩 raw physical 约束，不把空集改成闭合；残差恢复分支仍无方向
权限，也不产生 physical region。一个 region 仍只是一份相关测量，不增加角色权限或独立 rank。
Phase 的 required seed binding 可消费这份闭合事实：只有 `DIRECT_TRACE`、覆盖三个独立区域且按
原 registered trace lattice 连续跨幅的 family，才可在非空 `PhysicalLineRegion` 证明下测试自己的
seed，不因统计代表 residual 超过连线距离而提前删除。Optional matching 仍遵守原 residual 门槛，
不让额外粗糙边缘改写其它 anchor 的假说；局部短线、aggregate、宽缓材料与无物理证明的恢复线
不享有该豁免。Native full interval、角色资格、全局 phase residual、独立权限、完整保护及 Gate
继续分别核查，不以物理直线闭合代替照片边界权限。该路径复用原 seed 与拟合上限。
实现从一条原始 interval 与原 slope 上限得到有界初始矩形，顺序裁剪全部 `2N` 半平面；
每边最多 `2N+4` 顶点，时间 `O(N²)`、存储 `O(N)`，与原斜率可行性检查同阶，不增加 query、
TIFF 读取、候选或 LP。闭区间比较仅沿用 `1e-9 px` 数值容差，防止大坐标相消丢掉相切顶点。
开发报告保留 joint region 并从原始 transition 重建验证，不能用两个独立边际区间替换它。
拟合器返回的 residual 必须与同次 `selected_points` 顺序一致；按 trace 排序测量点时同步排列 residual，
使每个残差只与自身的 localization width 配对。代表直线和残差全集不因排序改变。

已有 aggregate 支撑且自身角色获权、带原生物理域与 residual/localization 保护的
`DIRECT_WITH_AGGREGATE` 长轴边，可在首次 phase、W 与 topology 编译前取得独立连接约束。
`sequence_connections.py` 只沿父边实际首末 raw trace 之间的原 query corridor 补测，使用同一灰度、
完整 baseline 归一化和原单峰选择器，不读取候选位置、W、照片模板或黄金。完整父集合先登记，
原峰来源、极性、同源别名、源域或组侧翼缺证时逐项保存 unavailable，不按最终成功项缩小义务。
Sequence corridor 使用原 query 的完整整数坐标域与同一 baseline 的 kernel 可观察整数域之交集，
精确复现原 registered window 已实际测得的域；声明搜索范围触及 TIFF 外缘不再使内部已测数据失效。
原 query、ownership、完整 baseline 归一化、trace SHA 与全部原峰／别名保持；任一必需原峰的完整
physical interval 不在交集内、原组缺侧翼或交集为空时仍拒绝。不能按 parent、响应分量、模板或有利
前缀裁窄该域；密集分量触及交集边界及密集 OR 组缺侧翼仍拒绝。共享 BridgePlan 与 Cross continuity
的 kernel 可观察性合同不变。
原峰对应的连接测量分两阶段：先按完整原域保存三份密集响应 mask、原 trace SHA 和原 corridor 的只读数值响应，
不提取密集峰；完整重放原点分量及源上下文后，仅为必要连接仍成立的父边执行原查询的完整提峰。
精测消费同次保存的响应和原三份 mask，不重新读取源行、归一化或计算完整域 SHA；四个选峰数值字段、
原 normalization／query／scale／trace 上下文和单峰选择器保持。首像素前即预留信号测量、
全部潜在精测及两阶段证明的值访问上界，并预检信号、guard 和精测的数据峰；精测物理证明继续按
完整 batch 实际保留量在使用前预检。精测仍使用完整原 span／corridor，不按分量裁窄。原始失败、
信号失败及精测失败均在完整父账本中保留。Guard 只解码实际请求行的有符号 mask，不解码未使用的
OR mask，不执行峰组或物理直线裁剪；精测后的完整证明仍分别完成这些核验。信号通过不产生约束；全部信号失败时，精测义务为空，
这是已完成的 unavailable，不是工作超界，更不是解释的物理反证。
原峰对应证明要求全部原始点落在同一个四连通有符号响应分量，分量不能碰 corridor 坐标边界；逐行必须只有一个
相容原峰，无重叠别名，完整 OR 可信组两侧均可观察，且该峰的完整 physical interval 正好覆盖原单峰组。
每条原 trace 的信号 SHA 与原 baseline 一致，原峰与完整物理区间不得替换。
连接规划先复用每个原峰采样点的 `gradient_z`、`tone_z`、`texture_z` 与极性，检查同一有符号 AND
响应的必要条件。数值来自完整 baseline 的原选峰坐标，不使用 localization 中点、aggregate 响应或
局部重新归一化；阈值相等仍通过。任一原峰不满足必要响应时，请求记录
`original_signal_unavailable`，不再为该请求补测密集连接。完整父边、原始点、查询、别名和规划费用
仍保留；这只证明该连接证明不能成立，不排除照片边界或历史解释。通过原点检查仍须完成全部中间
行、四连通、组侧翼及共同物理域检查。新增标量访问由原完整规划上界覆盖，不按成功请求缩小父账本。
相容性先使用父边原始 `PhysicalLineRegion` 在该 trace 的投影：仅排除完整峰区间严格落在该域外、
不可能属于该父直线族的分支，沿用原 `1e-9 px` 算术容差，保留相切和容差内竞争。不按 canonical
距离、模板或已选行的前缀域选择峰；域内仍有多峰时保持竞争。原响应分量中没有所选原峰时记录
`dense_peak_unavailable`；已有同分量峰但均与父域不相容时记录 `physical_domain_unavailable`，两者均不授予约束。
域外原峰仍完整保存在 batch 和其它解释中；这里只否定其属于当前 parent，不排除其物理存在或照片解释。
筛选后仍核验全 query 的原峰别名和完整 OR 组，不把所选 raw 区间裁成与父域投影的交集。

两种完整测量策略在首像素前共同规划，原峰对应策略完整准入时优先沿用；只有它不能完整容纳、而
`connected_signal_enclosure` 的整批工作与内存均能容纳时，才使用独立的完整信号包络证明。该策略
不保存四路数值缓存、不提密集峰；同次完整原域测量额外保存梯度尾部 mask。因原可靠梯度峰
`peak_z >= gradient_z_minimum`、非负 `local_noise` 及半高比例 f，半高阈值必不低于
`f * gradient_z_minimum`；额外 mask 只记录不低于该下界的梯度支持，用于检验所有可能半高尾部是否
观察完整，不降低原检测阈值。原父资格、原点、来源 SHA、原查询与别名检查保持。
全部原始点仍须位于同一个不接触 corridor 边界的四连通有符号 AND 分量。每行保留触及该分量的完整
credible OR 组；任何所触及组缺少侧翼仍拒绝，仅可按原父完整联合域投影排除严格不相容的整组。
原 trace 的完整组必须与原 raw 区间完全相同。相容的多个组全部取 hull，不能选较窄分支或截成投影交集。
包络涵盖物理 hull 及与之相交的全部完整梯度尾部 run；尾部触及原 corridor 边界时保持
`dense_localization_unavailable`。全部密集行仍与原父域求同一个非空直线联合域；逐行各自可行不足以通过。
该证明与普通 signal guard 分开，constraint 明确保存 `basis` 和逐行完整 localization 包络；普通
guard 仍不能授予约束，Cross 原峰证明也不接受该替代基础。它不增加角色、rank、边对、照片序号或终端权限。

成功时把全部密集行的完整物理区间与父边原 `PhysicalLineRegion` 求共同域；空集保持 unavailable。
逐行投影相交不能代替该完整联合域检验。共同域收窄也不能抵消新增实测误差；新密集统计保护可能扩大，
必须完整进入有效位置范围和 mandatory 保护，不能据域收窄直接宣称输出预算恢复。
有效位置范围取该共同域在原 reference 的投影、原 residual/localization 保护、材料中心保护和新密集
残差保护的 hull。新保护以原 canonical 直线为代表，半径为所有密集点的
`max(abs(residual) + localization_width / 2) + line_connection_allowance`。
完整信号包络证明的半径则覆盖所有逐行 localization 包络端点到同一原 canonical 直线的最大距离，
并增加同一个 connection allowance；原统计与材料保护同样继续取 hull。
父边原 full、物理域、canonical、fit、raw 与身份保持，新增约束同时进入 placement 与 topology 观察，实际供 phase、W、
邻接和输出使用。连接不新增角色、独立 rank、照片边对、序号、终端或物理反证权限；失败不删除旧解释。

同一份 registered 灰度窄带一次产生 gradient、tone、texture、polarity 与纵向一致性等 typed
measurement。它们共同描述同一个 observation，可以互相加强、否定或形成 missing/conflict；不能把增强图、
另一套阈值或另一次读取包装成平行 detector，再按最高分挑赢家。

长、短轴均可保留原峰来源：source 身份、轴和实际 trace、完整归一化域、固定核与阈值，以及
坐标／gradient／tone／texture／有符号梯度数组的 SHA。每个峰组另存完整可信域、自然梯度极性分区、
全部候选原峰坐标和原分峰方式。只有两个 view 都完整包含该组、全部来源字段及所选原峰相同，才证明
同一原始峰；坐标接近或区间相交不构成此证明。组外噪声、定位区间和完整物理区间仍属于各自测量。
Sequence baseline 与 anchor windows 保留原单峰规则，Cross 保留反向梯度分峰；重放必须冻结同一选择器。
完整捕获也为 tone／texture 选出的 secondary 峰保留同一候选引用，其 reference 极性为 0，表示没有
可靠梯度分区；原 transition 的实际微弱有符号差仍独立保留，可为 -1／0／1。重放核对原梯度低于阈值、
tone／texture 达到原阈值、单个候选和完整原区间，不能把引用极性改成实际弱差的符号。完整捕获不得
遗漏任何保留峰的引用；整批失败仍清空来源组及引用。Sequence／Cross 的 AND 连续连接另须可靠梯度引用，
secondary 身份不能凭局部信号、旧强响应 batch 或来源完整取得该权限；缺可靠梯度与原极性冲突分别记录。
来源只证明相关原峰，不证明 trace 间连接、照片角色、边对、序号或终端，也不新增独立支撑。
来源捕获超界时丢弃该 query 整批引用，原测量仍保留，不能转授失败前缀的权限。

`registered_transition_measurement.py` 检查定位峰的半高尾部是否连通实际测量域边界。源边或 query
截断的峰尾不能以可见部分的中点冒充精确边界；较宽的 tone/texture 支持组仍可延伸到域边，
不要求整个支持组闭合；既有极性分区保持不变。
峰选择复用同一梯度资格掩码，以数组索引完成原分组与最大值选择；同值峰仍取较小的原生索引。
长轴及区域聚合的单峰规则、短轴的反向分区规则不变；索引只在同次 trace 内存活。
每种 localization 的组外噪声中位数在同次提峰内复用排序与 inverse rank，最多两种，不跨行或查询缓存。
每组仍完整排除自身全部坐标；删除 rank 为 `d_j` 时，剩余第 k 个值的原 rank 为
`k + searchsorted(d_j-j, k, side=right)`。奇偶中位数沿原 NumPy mean 合并，严格多数零与非有限值
保持原处理；完整原峰、定位、物理区间、噪声和 prominence 不改变。行排序及全部组删除合计
`O(Q log Q)`，替代逐组重扫整行，不能省略弱组或竞争峰。
只有一个候选峰时，完整物理组已经是其分区，直接复用原组；有序组内的峰索引用二分查找，
不再构造等价的全组坐标筛选和相等掩码。多峰仍使用原完整分区与定位规则。
Transition ownership 只分配已有峰，不是像素缺失边界；查询执行完成也不证明
测量核无法覆盖的源边区域已被观察。
邻点仍满足同一半高峰条件时，即使低于登记阈值，也继续在当前测量数组中探查实际侧翼。
探查不扩展可信组的 localization/physical interval、不合并或重复创造 observation；有完整实测侧翼的
弱峰仍保留。只有尾部真实连通缺测域的峰不登记精确位置，这不构成边界不存在的反证。
每个峰的每侧探查至多经过当前 trace 的已测坐标数，不新增 TIFF 读取、query、数组或候选搜索。

### 6.2 `SeparatorBandObservation`

`SeparatorMaterialPolarity = dark | light`。同一个 candidate-independent registered measurement
owner 只配对每条 trace 中相邻的反向 edge：`- / +` 描述暗 material，`+ / -` 描述亮 material；不得跳过
中间 transition 拼出更有利的 pair。Band 保留 polarity、material 宽度、位置区间、两侧 edge identity，
以及三个固定高度区域各自的 oriented tone contrast、core texture 和 typed state。一个 separator 的两条
edge、band、多条 trace 和全部梯度像素仍是一份物理证据，不能变成多票或第二 detector。

配对账本逐条保留实际相邻的 trace；材料采样、独立区域计数及 band 的 transition provenance 只消费
这些 trace 与两侧 edge 实际支撑的交集。同一对 edge 在别处相邻不能授权跨越当前 trace 的中间
transition；已经登记但未成功拟合为 edge 的 run 同样构成屏障。固定的三个空间区域不因过滤而重划。
相邻次序以当前 trace 的原生 transition 坐标为准，不用 run 的全局代表坐标代替。相同原生坐标若
仍对应多个不同 family，则该 trace 无唯一邻接，不按 identity 排序挑选。登记 transition 构成的逐线
索引只在当前 owner 内存活，空间为 `O(N)`，逐线排序总工作不超过 `O(N log N)`；不增加像素读取。
配对端点还必须与该 edge 实际保留的原生采样点一致；同 family 中被拟合剔除的点继续作为已登记
变化形成屏障，不能替换采样端点后跨过它读取材料。

每个高度区域只有在 oriented material contrast 的完整下界同时高于 uint8 量化步长与该区域 core
texture 上界时才为 `supported`；否则明确为 `tone_unresolved` 或 `material_non_uniform`。不同区域不能各自
贡献 tone、texture 或 polarity 后拼成一份支持：

| 已观察区域与 material 状态 | `SeparatorBandObservation` | 权限 |
|---|---|---|
| 至少 2 个独立区域一致支持同一 polarity | `support` | 只形成局部 material support |
| 3 个区域全部支持 | `support` | 可建立 source-wide END→START pair authority |
| 3 个区域均已观察，但支持少于 2 个 | `contradiction` | 不授予正向权限；同角色 edge 竞争产生 `separator_material_conflict` |
| 少于 2 个区域支持且没有完整三区域反证 | 无 band | `unavailable`，不得推断缺失证据 |
| material gap 超出当前 normal gap 上界 | 保留原始 material fact | 不得创造 normal phase、ordinal 或直接角色权限 |

局部 band 只能连接两条已经由各自像素观察取得相容角色的 edge，不能覆盖或创造角色；存在多个局部解释
时不按强度或距离挑选。正常范围内的 band 可以提供 phase anchor；只有它的两侧 edge 已共同绑定到同一个
明确 adjacency 时，实测宽度才能约束该处 local advance。亮、暗两种 polarity 使用完全相同的权限和
失败合同；极性本身不参与 winner 评分。

同一测线上，多条 run 若引用同一个原始峰，该处只计一个物理采样点。若多份拟合均保留该点，
只有已登记同源组里唯一同极性且完整包含其余原峰集合的拟合可代表该点进行相邻材料测量。
同位置的不同原峰、未获唯一归属的拟合与没有拟合保留的原峰继续阻挡相邻边对。代表关系只参与本次
材料测量，原观察、物理区间和角色仍分别保留。完整原峰集合的核验每组执行一次，逐测线仍最多测量
每个相邻位置的一对边。开发报告从相同的原 profile、峰身份与拟合记录重放。

`native_leading_role_front.py` 核验正向片带首段的原峰归属。同源组有两条已登记 START 解释，且原测线完全
相同、只在一条测线分别绑定正向峰和后方反向峰时，才读取接面。两种测量尺度的原 RGB 有符号响应须通过
正向解释的全部原峰区间。原片基取自独立确认的三区域暗分隔，接面两侧分别须与同一片基分量、同一含三区
原占据单元的照片分量连通。反向峰须完整位于该照片分量内并与同测线接面分离，才可排除其 START 角色。
原观察、全部历史候选和其他角色仍保留。该反证只传播到 phase 的有效解释选择，按相同原角色在 pitch 前及
最终 phase 复用。查询、片基、像素范围及带预算的读数随原图报告重放。工作共用原片材池，每个原同源组的
候选对、占据格、原 RGB 量测和返回账本分别预留。

直接边的三个高度区域均已观察、代表位置之间的取样却因弱色调或不均匀留下反证时，可核验同一边对的
确定内部。逐 trace 取严格大于左边原生位置上界、严格小于右边原生位置下界的全部像素中心，每条至少
两个。全部原相邻 trace 须保留，且全部中心须共享同一原生 uint16 RGB 和对应的登记灰度值。
同一原峰的外侧 tone 与该内部值按原判据逐区域核验，三个区域全部为正才形成直接材料支持。
有未观察中心、原生色差、缺少任一区或原侧翼证据仍不足时，原材料反证保持。保留原边、原始完整
位置区间、间隔、竞争材料与原相邻关系。新证据只确认这对边之间的可观察材料。
在聚合登记后、Sequence 连接前预留整个直接测量批次。设 `L` 为源长轴像素数、`T` 为原 trace 数、
`R` 为原直接 run 数，预留 `8LT+256RT` 次值访问、`256RT` bytes 保留量和 `16384+1024T` bytes 暂存，
共同计入原源预算。相邻原峰之间的严格内部在同一 trace 上互不重叠。预留不足时沿用原材料测量，
普通报告回读原相邻性、确定内部、原侧翼对比度与逐区域样本数，开发报告再核对本次完整预留。

原生宽缓分隔带的侧翼来自原始 16 位 Rec.709 亮度。其材料内部沿同一测线读取实际相邻原峰之间的
全部确定像素中心，在同一量纲计算亮度均值与相邻差分的绝对均值。亮度差和纹理除以 `65535/255`，
进入现有的 8 位码值对比、纹理和空间区域判据。两侧均值回链到该 fitted edge 保留的实际原峰。
不足两个确定中心的测线不计材料样本，原相邻峰记录继续保留。混合精度或原生测量预留不足时，
该原生边对无材料带。8 位宽缓测量继续使用原登记灰度。

原生宽缓内部在直接测量预留之后使用同一源的余额，按完整宽缓 profile 的 `L`、`T`、`R` 预留
`24LT+256RT` 次值访问、`256RT` bytes 保留量和 `16L+16384+1024T` bytes 暂存。
两批访问与保留量相加，峰值取两批执行中的较大值，宽缓阶段计入仍存活的直接结果。
报告保存原峰对、逐线原生均值与纹理、原 profile 及工作预留；普通报告回读完整相邻性、统计和正式
分隔投影，开发报告从本次完整的测量与聚合账本复核预留及外侧材料路径。

已获三区域材料支持、两侧完整原生区间仍可能接触的边对，可在原 TIFF 的有界走廊补测。同极性像素
响应须分别贯通到每份原峰区间，在全部三个原区域各覆盖多数测线。每侧连通域须唯一，且与其原生直线
域共有可行状态。两侧共同参考测线和完整条片范围的最坏间距均严格为正，才保存该边对的实测间距。
两条边和全部原始保护区间继续参与裁切几何。测量沿用原生 Rec.709、原测线与同一条片，按原扫描方向
映射条片的横向跨度，结果只供该材料对消费。没有足够测线、原峰连接断开、材料身份竞争或预算不足时，
沿用原有间距与判断。

### 6.3 跨高度 aggregate 与宽缓 material boundary

`SEQUENCE_BASELINE` 在全部已登记 trace 上生成全长测量，`SEQUENCE_ANCHOR_WINDOW` 只切出已经登记的
坐标与 transition ownership。固定的三个高度区域使用两种测量来源。

- `CROSS_HEIGHT_AGGREGATE` 在原有局部 signed gradient、tone 与 texture 上联合弱信号；
- `BROAD_MATERIAL_TRACE` 在每条真实 trace 上同时使用 `0.25 mm` 与 `0.50 mm` 两个物理尺度的 signed tone、两侧
  texture 与 material uniformity。两个尺度必须保持相同 polarity，同一侧必须在两个尺度上都是更均匀的
  background，完整 tone contrast 下界还必须高于该侧 texture 上界与对应量化步长。

宽缓响应优先使用同一批 trace 的原始 16 位 Rec.709 亮度，复用粗测的核和一个原生码值量化步长。
首行读取前按完整 baseline 预检三通道读取和数值缓冲。设长轴源长度为 L、trace 数为 T，读取费用为
`3LT`，单行原生亮度、数值与差分缓冲为 `16L + 8max(0,L−1)` 字节。资源不足时整批沿用既有
8 位宽缓响应。Sharp、跨高度聚合和原峰来源继续用原灰度测量。Baseline receipt 登记原生读取费用，
各窗口的宽缓峰标记所用亮度精度。普通与开发验证按原整数源长和完整 trace lattice 核对这份费用。

Broad 不再将不同 trace 的 tone 求均值后冒充代表点坐标：不等对比度会移动聚合峰，甚至在真实直线
边界上排除代表 trace 的真实位置。每份 `BroadMaterialTraceObservation` 的 canonical、localization、
physical interval、polarity 和 background 均来自同一个实际采样峰，并绑定原 query/trace/空间区域。
关联消费完整固定 lattice，沿用原缺测步长、连接距离、方向上限、polarity 与 background 相容条件。
每条路径每个 trace 至多一个真实峰，并逐点裁剪同一位置/斜率物理可行域；不存在共同直线的路径不成立。
保留全部满足支持条件的极大 raw 集合；两个互不包含的解释不能因长度、距离、强度或输出质量而互相淘汰。
每个 broad 高度区域内部要求多数真实 trace 支持同一
polarity 与 background side；分母始终是该区域全部 registered traces，缺测不能缩小分母。
最终拟合裁点后再次检查三区域多数；区域存在、平坦贡献线和另一种材料峰不能代替真实点支持。
三个高度区域还必须在
位置区间、方向区间、polarity 和 background side 上一致。宽缓通道不伪造 gradient，不降低局部 edge
阈值，也不扩大既有 query、transition ownership、local measurement halo 或 TIFF 读取。它只复用已经
完整登记的全长 baseline；新增数组和计算完整进入工作量检查。峰提取的数值 scratch 保守计入每坐标
144 bytes，覆盖原掩码／索引、至多两份排序与反向 rank，以及构造和当前组删除临时量，并与同时保留的
trace 缓冲相加；该数值缓冲预算不冒充进程 RSS。固定 trace 上的全部峰各
提取一次。原 cross-height 弱梯度聚合与 sharp 最近邻跟踪保持独立。
最近邻跟踪的热循环只计算一次候选距离，预先区分 direct 与 aggregate 极性要求；仍按原 trace、
gap、候选次序和互为唯一最近邻条件遍历，同距歧义、缺测规则与全部计费不变。
每步结束时即移出过期轨迹。下一步同一 gap 内的轨迹共享同一条原测线的距离上限。每条轨迹至多
提议一个点，收齐整组后再按点判定唯一互选。已付极性工作总量随各分项同步累计。
长轴边段的主极性按本轮原峰集合计算一次，极性不合的组合无需构造并排序峰集合。合并重复边段后
重算所有主极性。分离边对按原索引顺序各枚举一次，连通分量仍整组拟合。
当前 trace 复用原 trace、坐标和身份顺序，逐行提取一次坐标供二分查找。坐标引用替代原逐行排序副本，
极性工作预检直接读取原坐标。区域划分复用完整测线域的两个端点和原三区公式。先把原距离上限
向正无穷移动一个binary64值，再对坐标加减端点向外移动一个值，覆盖差值与端点运算的舍入；
仅扩张结果端点不足以覆盖减法消去。窗口内仍执行原 `abs(delta) <= allowance + 1e-12`，故数值
门槛不变；重复坐标、原始索引顺序、极性和已连接点过滤全部保留。此预筛只省去确定不满足原
距离谓词的比较，继续使用原像素查询、候选、路径、拟合与工作预留上限。

`broad_material_association.py` 在测量完成时对每个 query 运行一次，reference 为完整 lattice 两端的中点；
后续跟踪只消费 receipt 中的路径。先按原连接规则划分连通分量，再以深度优先顺序检查路径；分量没有
独立投票或角色权限。初始连通分量的点对热循环直接执行同一相容谓词，缓存外层点属性；
包括同 trace 拒绝在内的每次检查仍按原顺序计费，不省略点对、改变预算或保留邻接矩阵。
遍历从逐 trace 峰数序列较小的一端开始，只调度搜索，不选择完成后的解释。
三个 registered 区域沿网格连续排列；初始有向连接图逐区域闭合 quota，以每个端点当前区域的最大
prefix/suffix 支撑数筛去不可能属于合格路径的 raw。该筛选只证明原连接条件下的支持，不授予物理
直线权限。后续在同一 raw 宇宙中，以同 trace 多峰、断开的相邻连接或共同物理域为空建立冲突分支。
单调必选 raw 只缩小分支；物理不可能性证书向外保守扩张，最终可行性仍由原闭集半平面 owner 判断。
完整可能 raw 宇宙包含于一份已证明可行且合格的路径时，省略该分支；若宇宙仅有一个 raw 不在该
已完成路径中，剩余搜索必须包含此 raw，省略它的解释已经由该路径覆盖。该传播只排除严格子集，
不选择两个非包含解释。四 raw 物理冲突只有在同一向外扩张算术再次证明时，才缩为三 raw 证书；
必选点传播直接复用原分支明确的新增成员。分支按物理区间宽度调度，不影响保留资格或最终选择。
有必选点的分支还检查同一斜率能否同时保留三区域的 trace 多数。每个 trace 的可选 raw 必要区间先取
`[min(lower),max(upper)]` 外包络，只投一票；区域有 N 个 trace、需 Q 票时，第 Q 小 lower 和第 Q 大
upper 是共同斜率的必要上下界。三区域与既有 bound 取闭交集，严格为空才否定分支；相切端点保留。
该条件仍不是共同直线证明，不选择 raw、边界角色或照片归属，最终保留原完整物理闭集核验。
区间外包络在原 trace 分组遍历内整理；每区只保留 `N_registered-Q+1` 个最强端点，六个缓冲合计至多
2T 个数值槽，不能收紧既有 bound 的端点不写入缓冲。收紧后在下一次分组中同步过滤 raw mask 和范围
字典，传播至固定点。可选成员被排除后原必要 bound 仍可复用；新增必选点后重新整理。每次实际 quota
传播检查和由收紧触发的下一轮分组分别计入 extension attempt，区域检查仍逐项记录，派生上限保持。
小于完整三区域 quota 总数的分量直接不合格；区域分母与后续多数检查保持。末尾可选分支复用
当前栈帧，每次递归都必选一个新 trace。完成后保留全部
合格的包含极大集合，包括较短的非包含解释。

每份必选 raw 集合只在加入新成员时构造为不可变 membership，当前分支和子分支入口直接共享，
不重复扫描同一集合。四类扩展均来自当前池中尚未必选的不同 raw，先按原顺序检查已有范围及新增
成员间的物理点对；全部成功后才物化原必选前缀与新增成员。成功仍收取原构造费用，失败保留全部
已执行检查且不复制旧集合；不新增 mask、缓存或提高 `5P²` 上限。各分支仍独立拥有新增集合，
不改变必选身份、范围或最终闭集裁剪。原分量存在
同 trace 竞争时，物理闭集裁剪先处理当前完整路径两端，再处理其余原约束；无竞争分量保持原 trace
顺序。该顺序只减少临时 polygon 工作，不省略半平面或改变 epsilon，最终资格仍由完整共同域拥有。
裁剪确已失败后，向外保守冲突证书先检查实际失败 raw 与路径两端，再检查其余原点对。
无同 trace 竞争时也使用本次裁剪的实际失败位置，不再用首 raw 代替；原 polygon 裁剪顺序保持。
索引映射不新增集合或缓存；小证书仍须经原向外保守算术核验，未获得时返回原完整池。
完整冲突 OR 分支、全部极大集合与原工作／存储上限保持；逐照片短轴关联共用同一数值规则。
每次从当前可行峰中先展开选择最少的竞争 trace。在已有的测线遍历中对每个竞争组计一次成员检查，
复用该组的原峰索引。每组的最宽区间留到可复用尾分支，等宽保持原末选优先。
分量原峰多于完整登记 trace 数的两倍时，使用本分支已经传播的可行斜率区间，其宽度同时受已要求的原峰限制。
其余分量沿用原物理位置区间。逐项计入区间访问，斜率区间另计一次原峰索引访问。尾分支仍包含原零峰情况，
每条路径继续通过原完整物理域和空间覆盖核验。

每份 query 的 P 是全部实际 broad 峰数，T 是完整 registered trace 数，不按局部边界裁小预算输入。
点对检查、半平面顶点距离计算及 raw 成员检查合计最多 `5P²`，每次操作前预留额度；三区域 quota 检查
另按实际 seed、extension 与完成路径次数计数。搜索深度至多 `min(P,T)`，完成的极大路径至多 P，
raw mask 按实际 Python limb 操作计费，存储由运行时 digit 位数和字节数折算成 8-byte 数值槽；
物理点对缓存只服务当前连通分量。单 limb 分量最多保留 P 项；跨多个 limb 的分量可以使用 `2PT+2T`
池中扣除已完成路径和分支临时量后的剩余数值槽，每项计三个槽。搜索需要新增空间时，超过 P 项的缓存先
付清理费用并释放，再核对原存储上限。进入下一分量和整理最终路径前都释放原缓存。命中计查询费用，未命中
计实际点对计算；完整冲突搜索和原物理约束保持。
初始连通点对使用独立 float64 运算与最多256元素的固定块；减法、绝对值、乘法与两次加法
顺序和 epsilon 保持，含同 trace 拒绝的全部点对仍按原顺序计费，union 顺序不变。块不足额度时
只计原剩余操作并清空结果；不暴露部分连通分量。新增数据列与 scratch 共 `18P + 26B` bytes，
在分配前折入8-byte动态引用槽，受原 `2PT+2T` 上限约束，进入后续搜索前释放数组及其视图。
空间不足或输入不是原生 float 时执行同一标量谓词，不改变物理选择或资源上限。
根分支与后续分支统一持有同域的有序必要区间字典；根分支各项共享原无约束区间 tuple，分配与成员
写入先预留并计费。无必选成员的根分支只保存一份端点 tuple，按字典键数加两个端点计量；尾排除仍
保留该共享关系，新增必选成员后的独立范围仍逐项计量。尾排除不再重复解码 mask。
初始 DAG 已排除的 raw 保留在完整输入账本。搜索位图只给原可达证明保留的 raw 编号，复用原分量列表
的所有者，释放压紧前列表。完整分区分母、物理约束、原始 P 和 T 及数值上限继续使用原输入。
可装进一个 8-byte 数值槽的分量在原 rank 表内保存位值，准备时按实际 Python limb 付移位费用。
整张原表在同次 query 内至多保存 P 个键值，继续使用 `64P+80T` 固定索引预留。

选择数相同时，跨多个 limb 的分量优先原遍历末端，将已完成路径的包含比较留在终端。
完整原冲突选项、严格子集淘汰及极大集合检查仍参与。单 limb 分量继续使用入口包含传播。必要范围传播
排除峰时，超过一数值槽的位图从同次有序范围字典重建一次。重建预留四个完整位图的临时槽，逐项计入
幸存者、字节缓冲及整数转换。单槽位图继续按单峰更新；原 `5P²` 与存储上限保持。
最终有 C 份路径时，先用一 trace 至多一 raw 的 `C·T+max(T,ceil(P/64))` 槽上界检查原动态剩余空间。
空间不足时逐 mask 精确计数并收费。单 limb 的 mask 复用原 rank 表的位值；多个 limb 的 mask 按实际
limb 数付转字节费用。用固定的 256 项表取各字节内的置位偏移，逐字节及实际还原的原峰逐项计费。
缓冲在生成最终路径 tuple 前释放。选中成员按原搜索顺序或反向交付 ID，路径之间继续按原 canonical ID
次序排序。原完整路径资格与 `5P²` 上限保持。
Mask 使用正数包含／排除运算，初始移位计入进位 limb；补集 AND/XOR 的第三个临时 mask 在运算前
预留。每个活动栈帧按同域字典的入口成员数预留临时索引空间，直接复用其已知基数；
同帧后续排除只缩小成员，原入口缓冲仍由该帧预留覆盖。Mask 数值槽仍按整个分量计量，viability 前的
完整分量预检、父帧挂起状态及跨分量缓存继续独立计量，不提高原动态引用上限。递归前
释放分组数据，只保留已计量的候选池、分支序列与必要状态。当前分量的点对缓存按 key 和两个
端点共三个数值槽纳入动态上限，新条目写入前预留；不能用分量的临时空间代替缓存计量。
完整路径交付前释放当前帧不再使用的局部索引，保留父 `descend` 仍持有的原入口状态。终端预留为
`K_entry+R_slots_entry+2M+6`：K 是原 required 数，M 是该分量 mask 的数值槽；原范围含 R 个键时，
无必选成员根分支的共享端点占 `R+2` 槽，其他原范围按每项三个槽计入 `R_slots_entry`。
两份 mask 覆盖原入口与当前终端，6 槽覆盖原 bound 端点及最多四个 owner。完成 mask 仍另行计入。
清理使用重新绑定，不修改父帧共享容器；真实存活索引与 receipt 峰值继续受原 `2PT+2T` 限制。
必要条件传播在入口包含检查之后移除 raw 时，终端还须核对当前 mask 是否已包含于完成路径；只保留
包含极大集合。未改变 mask 时复用入口包含证明，不重复计费或保存另一份 mask。
必要区间传播同时维护完全同域的 raw mask，只移除既有必要条件已经否定的成员，并跳过子分支明确
排除的成员。原峰按测线顺序写入分支自己的区间字典，同帧尾分支删除时同步更新。在跨多个 limb 且有
同测线竞争的分量，有剩余数值槽时，同次遍历也整理幸存峰、测线分组和斜率外包络。额外临时量按
`3R+2T+2` 槽预留，R 为传播前池大小。分支第一次区域配额检查只消费同一字典的分组，交接后释放临时
持有者。空间不足、配额收紧或尾分支排除成员时按当前字典重新分组。原始访问、位操作、删除和实际分组
遍历逐项计费，原 `5P²` 与 `2PT+2T` 上限保持。最终路径继续通过完整物理共同域检查。
记录搜索深度、完成路径数、索引引用和 polygon 顶点峰值；索引与
顶点分别按 8/16 bytes，输入索引结构按 `64P + 80T` bytes 保守计入数值缓冲，再与同时保留的测量数组
相加。该新前端工作合同独立于 Cross/phase 的已有上限，后续拟合仍受原有上限约束。
既有 `sequence_edge_families.py` 仍可合并共享 raw 的完整片段，必须保留全部来源区域的原始并集，
仅在共享原峰且位置区间相交时计算各片段的方向范围。本轮各片段至多求一次，缺测也按原结果复用。
合并后重新建立索引，不跨片段集合复用。每个合并仍须
满足同一条物理线、连续支持及每个 trace 唯一峰；不能拼接互斥路径的任意子集。最终 edge 回链允许
原关联路径的拟合子集或该已证明的完整区域并集，不能把合法 family 合并误判为新增测量。
超界 receipt 保留完整输入身份和已执行工作，清空全部关联路径；原始测量仍保留，但该 lane 不能
取得 selected placement，Gate 的 producer coverage 失败。报告校验从同一 raw ledger 重放有界关联，
核对完整结果、工作与最终 edge 回链；它不重新读像素或选择 detector 方案。

完整 broad 路径进入 physical region 时，保留原路径全部 raw，以共同物理直线域投影 reference 位置。
定位峰在各自较宽的物理区间内可以弯曲；不得再按定位区间的最大重叠数裁点，避免隐藏已经成立的
竞争解释。Source region 必须回链到一份完整关联路径；后续 edge 拟合可以保留合格子集，仍须满足
原三区域多数及完整来源合同。

宽缓定位峰的尾部探查还必须在双尺度 `observable` 域内闭合；域外占位零值不是已观察到的信号回落。
这项完整性检查与局部峰共用当前测量 owner，不扩大窗口、补读像素或创造缺边反证。

两类测量都不知道 role、ordinal 或 placement。`aggregate_edge_support.py` 是 edge resolution 与
separator pair 投影的唯一 owner：

匹配先沿用原 query、polarity、角色和完整位置／方向范围检查；两边均有 `PhysicalLineRegion` 时，
还必须在同一 reference 下存在共同的位置／斜率物理域。保护余量的独立投影重叠不能代替该联合条件。
交集由 `robust_line_fit.intersect_physical_line_regions` 以原闭集裁剪和 `1e-9` 容差计算；
点、线段和相切仍保留。缺少任一物理域属于未知，保持原条件匹配，不冒充已证实的不相容。
每份原始 edge 的 query 集、角色集与空间区域数只编译一次，跨候选比较复用同一份原事实。

唯一绑定到 direct edge 且两边原联合物理域相交时，cross-height 支撑可追加一个由区域色调支持的角色。
原同一 query 的三个完整分区须各有达到原梯度与色调门槛的同号响应，两侧所有原均值至少隔一个原 8-bit
码值。恰有一侧在各区均值的跨度不超过一个码值时，该侧支持相应 START／END。通过
`AggregateEdgeResolution.added_regional_tone_role` 将该证据绑到原边与支撑 ID，并把同一角色传给 phase。
原角色及联合位置／斜率域进入同一账本，相关证据只计一次。开发报告从完整原始分区与物理匹配重放角色。
cross-height metadata 另按 `1024A+16T(A+1)` 预留访问，A 为原 aggregate 数，T 为原 lattice 大小。
查询及像素数量沿用原登记。

| aggregate 与既有 edge/material 的关系 | typed resolution | 权限 |
|---|---|---|
| cross-height 唯一匹配一条空间支持不足的 direct edge | `bound_direct_edge` | 保留 direct native coordinate，以 `aggregate_union` 补足三区域支持，只计一份相关证据 |
| 每条相容原生宽缓路径都与同一条两区 sharp 边逐点唯一对应，各自共同直线域成立 | `bound_direct_edge` | 通过 `aggregate_union` 把完整空间支持传给同一条 sharp 边，计一份证据并保护全部范围 |
| broad 有一般匹配且对应证据未完整 | `matched_existing_edge` | 保留原生 sharp 坐标和资格，记录材料匹配 |
| 没有匹配既有 edge | `standalone_edge` | 只进入 evidence、report 与 Debug；除完整 separator pair，或下述合格 outer-material pair 的内侧 boundary 外，不进入 phase 或 placement |
| 两条已解析 aggregate edge 依次具备 END/START 角色，且其间 material 由三个高度区域共同支持 | `standalone/matched edge + aggregate separator band` | 作为一份 `separator_pair` 投影到 placement；实测 gap 可以约束该 adjacency 的 local advance |

原生宽缓补足要求 sharp 至少有两个原生区域。每条相容的宽缓路径须独立通过完整三区多数、原生精度及
与该 sharp 边的直线联合域检查，且只匹配这条 sharp 边。每个 sharp 原峰以原 `peak_source` 坐标核验，
同一原 query 和同一 trace 上覆盖该坐标的宽缓峰须唯一，且属于该路径。两侧证据须满足原梯度和次级门槛、
同极性及同一外侧背景关系。多条相容路径可在一条原测线上保留不同峰，条件是其余原峰、完整测线覆盖及
与全部 sharp 原峰的逐点对应一致。任何一条相容路径缺证或存在其它分歧时，整组保留原匹配状态。

`NativeBroadEdgeSupport` 逐路径保存原 aggregate ID、全部逐点对应和各自共同直线域。原 sharp 位置、
拟合、原生物理域和定位保护由原 raw 拥有，最终完整位置与方向保护取 sharp 与全部宽缓范围的 hull。
路径按原 ID 排序，首项提供单一聚合引用，其它路径保留自身匹配和完整保护，空间资格、独立 rank 与角色
沿用同一 sharp 身份。追加连接测量的资格由既有跨高度 aggregate 机制拥有。照片序号、分隔和输出安全
仍按各自完整证据决定。

同一批次在原聚合总池内预留完整路径比较、排序和保留量。若原生宽缓路径数为 B，新增比较与排序的工作量
按 `128B[T + max(1,bit_length(A))(I+1)]` 预留，T 为原 lattice 大小，I 为本批最长边界 ID 字符数。
凡登记了原生宽缓读取，普通报告都保存完整聚合输入和两阶段结果，包括没有获权项的批次。普通与开发报告
重放全部逐点匹配、各自联合域、完整保护及资源预检。开发报告同时核对原宽缓测量与路径登记。
| 匹配的既有 edge 已覆盖三个高度区域，或已由另一 aggregate 支持 | `redundant_existing_edge` | 保留既有 edge，不重复计票，也不能让未成 pair 的 aggregate edge 进入 placement |
| aggregate pair 的任一 resolved edge 已属于一组 supported direct/较早 aggregate separator | 保留原 separator 为 canonical | 新 pair 只作诊断，不能用另一侧重新解释同一物理 edge 或改变既有 placement |
| 同一 aggregate 匹配多个既有 edge | `multiple_compatible_existing_edges` | typed contradiction，不授予 aggregate 权限 |
| 多个可绑定 aggregate 竞争同一既有 edge | `multiple_aggregates_for_one_existing_edge` | typed contradiction，不授予 aggregate 权限 |
| edge/material 少于三个支持区域、跨尺度或跨高度状态冲突、角色不相容、coverage 不完整 | 无合格 aggregate pair | `unavailable`，保持原 evidence 与安全终态 |

单条 aggregate edge 不能创造相位候选。Standalone 坐标只有通过完整 separator pair，或下述合格
outer-material pair 的内侧 boundary，才能进入 placement；同一物理 pair 已有 direct band 时 direct 事实
保持 canonical，aggregate band 不再投票。缺失 direction 不是反证，但两份明确且不相交的 direction
interval 必须保留为不同解释。Development report 与 Debug 分别显示 local aggregate、broad material、
resolution、pair、typed failure 和工作量；Debug 不重新测量或求解。

`outer_material.py` 独占 `OuterMaterialBoundaryObservation`。它处理 source 长轴端部中“两条同角色 edge
围出一条窄材料带”的物理歧义，登记内侧 aperture boundary 假设与更外侧 edge 的相关关系：

| 已登记事实 | 结果与权限 |
|---|---|
| 唯一、物理最外侧的 START/START 或 END/END pair；material 宽度不超过模板校准 gap 上界；三个独立高度区域一致 | 内侧 edge 可承担首张 START 或末张 END 假设；不否定外侧 edge 已有的独立角色权限 |
| 只有两个独立高度区域，但外侧 edge 已有 intrinsic direct authority | 允许从外侧 edge 向内侧 boundary 恰好传递一次相关权限；不增加独立 rank |
| 内侧 boundary 是 standalone aggregate，外侧 edge 已在基础 placement ledger | 只加入内侧 boundary；outer fact 与两条 edge 保留完整 provenance |
| pair 位于内部、宽于校准 gap、存在重叠的最外侧解释，或外侧 aggregate 自身尚未进入基础 placement ledger | 不形成 outer fact，不按强度或距离选解 |

窄带的 tone/texture 与空间位置不能单独证明它在照片 aperture 外：照片内部的均匀窄条也能产生相同事实。
即使三个区域一致，也不能把外侧直接边界自动登记成反证；两侧角色身份、原生坐标和材料 provenance 均保留。
具体解释由同一有界模板的 W、pitch、ordinal、独立直接证据与后续风险条件约束；多解仍按原竞争合同处理。
该事实只消费现有 registered bands 与 edge resolution，不新增 TIFF 读取、查询、候选或 score。Phase owner
可以消费它来纠正首尾角色；Contact/Overlap owner 仍只查看加入 outer boundary 之前的基础 edge ledger，
因此 outer material 不能伪造 adjacency topology。Normal report 与 Debug 分别显示 observation、权限使用
和冲突；未进入选定 placement 的事实只作 validation。
登记账本的 `raw_material_bands` 及三份原生 profile 保留 direct、cross-height 与 broad 三类投影前材料带和
全部原始 run（包括未拟合的中间障碍），包含尚未进入 placement 的支持。Profile 须保留原 region 的全部
transition 及完整 trace 并集。每份原始带须回链到同一测量基础、原左右顺序及明暗极性的两条 edge、run 和原 gap；
trace 两端须满足原 owner 的原生相邻性，保留全部合格 trace 的完整双端 transition，各区域材料样本数
不得超过同区域的配对 trace 数。外侧候选的 supporting ID 必须解析到这些原对象及同一物理边对。
该保留不追加像素查询、拟合、角色、rank 或 ordinal；原生回链按每源三份有限 profile 核验，不逐成员重建。
开发报告用 `material_registration_validation.py` 从完整原输入重放原 aggregate 投影、outer 候选及 placement
边集合；材料宽度上限由原格式和扫描尺度重建，禁止借用后续 pitch／W 拟合改变的 gap 区间。回读
拒绝缺失支持、伪造身份及投影后的材料统计或几何变化。原始像素统计仍来自同次登记测量，回读不
重新采样 TIFF。仅合法派生 run-local 名称可以一一对应，原始支持 ID 和全部物理字段必须保持；
多份相同物理记录仍核验完整数量，同一原始物理边对不能换 ID 重复登记。
材料的原生回链只证明局部边对和角色假设；真实终端、同一照片 START/END 配对及绝对照片序号须另有
独立证据。完整查询覆盖、原生坐标获权、fit 的首末绑定或 source-clipped 分类不能替代这些关联。

短轴 coarse owner 使用固定、候选无关的 `COARSE_STRIP_SHORT` 查询：sharp 跟踪和 broad channel 共用
全部 9 条已登记 trace（每个长轴区域 3 条），每条只测量一次。Sharp 跟踪不再使用聚合 profile 的
五条子视图；完整 query 的 ordinal、原峰来源、实际 retained trace 和全部物理区间逐项保持。
原 TIFF 只 decode 一次。Sharp 继续使用既有 uint8 gray；coarse broad 从同一 canonical uint16 RGB 的
已登记 trace 计算 Rec.709 luma（0.2126、0.7152、0.0722），不做 percentile clipping，量化下限为原生
1 code。双尺度统计、texture/background 判据保持同一单位；其它 broad 和精测继续使用既有 uint8 单位。
开发报告声明该测量单位和作用范围，不能把单位变化混入原来的灰度噪声下限。
固定五条 trace 的 uint8 中位 profile 仍独立承担原聚合定位，保存全部聚合峰的位置与物理区间，绑定同一 query 与 trace
ordinal；峰坐标和数量受该单 profile 查询域约束。Runtime 与报告共用唯一端点归约，报告不能用
自行声明的短轴窗口筛掉原始 broad 竞争。新增保留峰按每峰三个数值槽计入原缓冲上限。
清晰边界跟踪使用全部已测 trace，仍逐线要求唯一相容峰、原三区域及连续性；缺测不补点，不按候选或
窗口预算选取子集。原拟合与物理闭合 owner 保持，完整 raw 的实际保留量及九条 trace 的峰捕获预留
进入同一 source 账本，不增加像素查询或资源池。扩大实际测量范围只减少有依据的域外外推，不授予
aperture、照片序号、phase 或自动输出权限。Coarse 查询 revision 为 v3，当前报告 schema 为 191。

Coarse 只保留全部合格的独立 broad side raw path，不进行 min×max 配对。每侧先在全局 Cross
512 observation 剩余额度内拟合一次，整批原始 side 数超过额度时不做部分拟合并返回 typed bound。
原 regular run/family 次数不计入这些 coarse sides；它们计入完整 solver observation 及专用 side receipt。
现有 Cross support interval sweep 独占配对和共同物理闭合；每次尝试（包括失败）在执行前占用原
4096 evaluated-fit 共享额度。Canonical/conditional 权限视图复用同一份完整候选池，不重复物理求解。
保留方案只复用本权限视图中完整 singleton group 身份相同的已有拟合；其它实际物化在执行前计费，
即使结果几何相同并被去重也不撤销计费。超界不发布部分候选或自动批准结果。
这里的 broad 只建立 role-free `ENCLOSING_SUPPORT_PAIR`，
不能建立长轴 START/END、phase 或 ordinal。

| coarse short 事实 | Cross resolution 与权限 |
|---|---|
| sharp 或 broad 单独形成唯一完整 pair | 可以进入第 8.2 节 |
| broad 两侧均为正确 outward background、每侧内部 polarity 一致、各有 3 个独立长轴区域、source-spanning、方向相容且 `H < span <= 1.1H` | broad pair 取得直接像素坐标权限 |
| 唯一 sharp pair 恰与一份 broad pair 的位置、方向和 span 区间等价 | 保留 sharp native coordinate；两份 raw proof 均保留，只作为一个相关解释 |
| 两份以上 broad pair 与 sharp 重叠，或仍有其它非等价完整 pair | 保留全部竞争，不能通过不具传递性的区间相交消除歧义 |
| 只有一侧、区域/连续性不足、source 边界不可观察、侧内极性或 background side 冲突、span 不相容 | 不授予 enclosing authority |

开发报告保留完整 coarse raw side、原 Cross input、所有通过物理闭合的 support pair 及真实尝试数。
回读从原 query 重建 raw path、单侧拟合和唯一 Cross 竞争；run-local ordinal 只在完整 raw path 一一对应后
绑定，不能用新的序号掩盖删点、候选遗漏、几何改变或工作量不符。

选中的 pair 仍须通过唯一 cross placement、source containment、content veto 和固定框内容包含检查。任何
long-axis broad standalone edge 都只保留为 observation；它可能是照片内部构图线，不能单独取得 outer 或
phase authority。

Broad 每侧保留完整 association path 的全部原始物理约束，不以 canonical Huber 代表线的残差删除成员，
也不从同一 trace 的多个点选择较有利子集；完整物理直线域为空时拒绝该支撑。Sharp 保留既有孤立
噪点过滤。开发报告逐侧回链完整 broad path 的实际 trace 和原物理区间，拒绝删点或缩窄区间。
共同 trace 只负责 midpoint 方向拟合、原三区域与连续性配对条件；每侧几何保留 `_fit_track` 最终
retained 的全部测量，不因另一侧缺少同 trace 而删除自身约束。两侧完整 raw
各自的物理斜率区间求交，并以共同斜率约束各自 reference 位置；每侧 observed 原样保留，不传播
另一侧额外误差。Source shared summary 的 trace 恰为两侧 intersection，observed 为两侧 hull，
canonical/fit/full 与两侧一致。Coarse 到 registered binding 再到 retained fit 的 raw 与 observed
逐侧精确回链；单侧新增 trace 不增加共同支撑数或配对权限。
Broad 的支撑坐标就是实际 retained trace，不再用区域全部参与线充当连续性证据。Sequence broad edge
也必须回链到同一 query 的实际峰，保留原区域分母及完整物理线域；无方向 edge 不免除来源检查。
Runtime 与当前报告都拒绝旧区域点 schema、虚构空间区域、跨 query 混合及不满足多数的最终成员。

### 6.4 Cross observation

Sharp coarse 与 TOP／BOTTOM 按第 6.1 节保留已登记灰度原峰来源，分别核验完整 query view 与原峰。
相同 secondary 原峰也可核对选峰身份，但边界角色、完整连续范围、全部别名与竞争延续仍须各自通过
下述独立检查；原始弱梯度本身不建立连续边或任何照片归属。

`coarse_native_association` 只消费候选无关的 base Cross registration。原 sharp track 的每个保留峰都须
在两份完整 TOP／BOTTOM 查询的原 trace 峰账本中有唯一原生对应；另一查询存在可能覆盖同一原峰的
观察时保持缺证，不能因内部角色不同而忽略。原生线须是非条件的直接登记、外侧角色获权、覆盖三区域并具有原查询定义的
source-spanning 连续支持。完整账本包含所有 observation、恢复的原始 atom、失败／成功 family raw union
和完整 membership 的每个 maximal union。凡含全部对应峰的解释，都须包含目标原生线的完整 raw 集合；
存在不同延续、未完成搜索或多个独立 canonical 匹配时不建立关联。该证明只增加各解释共同必需的
物理约束及已验证连续域，不选择解释，不增加 rank，不把支撑边改为 aperture，也不证明照片序号或终端。
归属搜索与新增条件线的拟合准入分别判断：全部 scope 均 `complete` 时，即使总体 receipt 为
`fit_bound_exceeded`，上述完整 raw 账本仍可用于独立关联。全部未物化 maximal union 仍进入逐项核验；
不执行额外拟合、不清除原超界状态、不授予条件候选输出资格。任一 scope 未完成或无独立 anchor，
仍不能使用该关联，不能按已完成的成员前缀建立证明。
局部边可以已获角色及 Cross pair 的纵向投影权限，但这两项不补足该边自身的 source-spanning 连续性。
只有共同原始点的片段或相互竞争的延续，不能借另一侧完整边、某一长线或全部延续的并集取得连续资格。

`native_trace_bridge_measurement.py` 与 `native_trace_continuity.py` 在 base registration 后补测原生边的
缺失尾段；输入只有原始灰度场、完整注册查询、原峰和非条件直接边，不读取 template、phase、W/H 或
人工参考。Parent 已有正确外侧角色、三区域支持、单一原始 raster run 及非空位置／斜率联合域时，
才检查原查询两端的候选无关延续。两份原始 TOP／BOTTOM 峰账本共同检查别名；所有可能原峰须唯一、
保留完整来源，并共同满足原物理域和既有 source-spanning 端部／缺测步长合同。不能从多个原峰中挑选。

每份原 corridor 的 search／ownership 必须恒定；密集尾段沿用原完整 baseline、尺度、核、阈值、
极性分区和原峰选择器，逐行完整测量后才截取 corridor。两个 corridor 共用相同 baseline 的实际行
归一化，不能在小窗口重算噪声。原端点选中峰必须命中同一正／负四连通响应，分量不能触及 corridor
坐标外沿；全部所需原峰都须命中该分量。分量内每条密集 trace 恰有一个原测量峰，原峰坐标及其完整
物理区间不能与其它峰混同。分叉、弱信号、来源冲突或缺测只形成 unavailable，不物理排除旧解释。
原始必需峰的完整来源组必须在自身原 query 内有两侧观测。密集报告另存原选择器的 OR 可信 mask
（gradient 或 tone／texture），正负四连通 mask 仍使用 AND；三者来自同一响应 owner，并分别保留。
被选原峰所在的完整 OR 组两侧须有 query 内实际观测的非可信 flank，完整物理区间也须位于该组内。
AND 分量不触边不能替代此条件：tone 可信组可在窗口外沿被截断，而内部强梯度分量仍完整。
缺少原组、原组截断或密集组无完整 flank 均不生成连续资格，不缩窗口、改选峰或删除竞争成员。
补测涉及的全部原 trace 的完整信号摘要须与旧 baseline 相同；所有密集原峰完整区间与 parent 原生联合域求交，
没有共同状态时不生成证明，不选择有利代表点。
原 corridor 包含核在源边不可观察的坐标时，整个新证明保持 unavailable；不裁短 intent 或抛出生产异常。

成功证明作为 `native_continuity_constraint` 附加在同一 direct binding 上。原 observation、raw、角色、
三区域数、原 `source_spanning_continuous`、拟合位置及方向保持；有效连续资格和同状态物理域由该独立
证明提供，新增的全部密集原始区间进入保护。Cross 选择、纵向权限、缺边精修及输出消费同一资格。
aperture 与 enclosing 两种用途都消费完整密集区间；enclosing 复用同一物理域与原 pair 的位置／方向界求交，
连续域外仍保留原方向不确定性保护，不只把连续资格接入准入。
每个历史成员仍独立核验自己的其余事实。它不新增 phase anchor、rank、照片序号、真实终端或另一侧角色，
不合并原 family 或删除旧成员。原 source-spanning 合同不变，不能仅因一个连通分量而授予资格。
规划按完整原点账本一次建立两侧索引；同一 parent 的同一 trace 只投影一次，仍检查该 trace 的全部原峰。
没有成功新增约束或相同约束已经应用时，复用原不可变 registration；不重复构造、验证完整原 family 账本，
原证据、失败义务与后续每个解释的独立资格检查保持。
普通及 development 报告保存原 base、完整查询／峰账本、密集 mask、全部逐行峰和逐 parent 结果；
报告从同一 owner 重放来源、连接、物理域及全部工作，不接受漏块、删峰、替换来源或移除已消费约束。

TOP／BOTTOM 与 Sequence anchor window 的灰度定位、梯度、tone、原一维纹理和全部 trace 保持独立原始事实。定位完成后，
`native_background_texture.py` 为全部原始 transition 登记原生 uint16 RGB 局部窗口；窗口中心固定为
原测量选中的峰坐标，不能按新纹理重新选点。先登记两侧整批窗口，再核验源像素、工作与临时量，
最后才读取像素；不读取 template、phase、fit、照片序号或人工参考。
批内暂存定位标量、原坐标和来源引用。纹理按冻结次序回填后一次构造并校验正式 transition 与测量集，
避免重复构造及重放相同峰组。来源捕获失败时清除整批引用，暂存记录不保留原峰组。纹理预算不足时仍校验
原测量并按整批失败处理。预留上限、输入顺序、原峰来源核验和报告布局沿用原合同。
新纹理使用同一 Rec.709 owner，不做 percentile 截断；在原 `0.25 mm` 窗口与 `0.05 mm` gap 内，
分别对长轴和短轴相邻像素差的绝对值求均值并相加。两侧差异必须超过一个原生码值才形成纹理偏好；
相等、低于该噪声下限或核越出 source 时不投票。原一维值继续保存在 transition 中，
`NativeBackgroundTextureQuery`／`NativeBackgroundTexture` 另存完整核、原峰、source extent、原生单位及结果。
各轴继续满足自己的原生区域、连续性和角色准入合同，正确外侧偏好须严格过半，不重复增加 rank。
此项测量只增加局部角色依据，不证明外侧连通、片夹材质、同照片、片段身份或未观察区间的连续性。
同一原 query 内，完整窗口按 source、轴、trace、切向半径和 gap 分组，只在原矩形至少共享一个像素时
复用两轴差分。`native_texture_profile.py` 保存原 Rec.709 运算次序；`native_texture_batch.py` 将
矩形并集分块，原始纹理块共享一个原像素；下述连贯纹理块共享完整均值核所需的原像素，保留相同相邻差。块不越出原窗口并集，不跨不同 trace 或
切向宽度；至多保留两块响应和当前窗口的拼接响应，消费后释放。首块能覆盖完整并集时只测一次，
各原窗口直接使用原始及连贯响应中的完整切片，仍按原计划保守预留工作和临时量。每个原窗口以相同浮点
加法归约和除法求两侧均值，输出的原峰、完整核和数值逐项保持。该复用不新增峰、
连续性或二维全域测量权限；漏检区域仍须有独立原始证据。

`native_coherent_texture.py` 在同一原 RGB 窗口增加连贯纹理测量，减少原始颗粒噪声主导局部方向的
情况。均值核边长固定为 `K=2gap+1`，只使用完整落在原窗口内的 K×K 像素；分别在原两侧内计算
有效均值场的同一两轴差分，不填充窗口外像素、不移动原峰或按候选重选尺度。原始纹理逐 bit 保持，
连贯结果另存 `coherent_state`、两侧原生单位均值和冻结 basis。几何不足时显式 unavailable；
差异仍须超过一个原生码值，不把平坦、低纹理或背景偏好当作片夹、照片身份或照片序号。
每份不可变原窗口的 requested box、源域可观察性及连贯核可观察性只派生一次，随该 query 释放；
不跨 query 保存缓存，不进入公开 report 字段。query／结果、source extent 和这七个派生数值／引用槽合计至多二十六槽，
仍位于原三十二槽 `256N` 保留量内。替换窗口或 source extent 必须构造新的 query，重新派生全部域。
同一 Rec.709 luma 只转换一次；用精确 `2^-27` 单位和 int64 可分离前缀求 K×K 和，完整有效和只
转换／除法一次，再以 float32 进入原差分 owner。完整 float32 亮度范围在 `[2^-4, 2^16]` 时，
最小间隔已是 `2^-27` 的整数倍，可直接精确缩放并转换。其余读数检查有限性与上限，并逐值核对缩放的
float64 与 int64 相等；缩放值上界 `2^43` 低于 float64 精确整数上界，故与反向缩放往返等价，非网格值仍拒绝。
固定转换继续收取原 `17hw` 保守费用；前缀面积超过
`floor((2^63-1)/2^43)` 时，在像素工作前拒绝整批。不同分块起点必须得到相同原始及连贯响应。

`coherent_sequence_roles.py` 只在原 Sequence 视图内投影新增角色线索：原生 direct 线须有完整物理域、
由原 lattice 的同一贯通 run 取得既有 source-spanning 范围资格，全部原点达到原强度门槛，
且每个原点都有完整连贯测量。同 trace 的原始别名不能增加票数，方向冲突时不新增该线角色；
该边没有测点的原登记行显式计为未知，全体登记 trace 严格过半、且至少两个独立区域各自严格过半，
才追加相应 START／END。已有角色、全部原点、坐标、保护及反证继续保留；两种纹理不构成两个独立
rank，不建立同照片配对、终端或序号权限。最终角色全集另存完整 projection，typed proof 从原始
parents 独立重放；构造或重放资源不足时撤销本阶段新增前缀，原有观察与已发生费用保持。
全局与逐区域投票分母始终是完整原 query lattice，不因缺测缩小；仍缺 source-spanning／连续范围、
只在已测子集过半或不足两个完整区域多数时，不新增角色。它不补造缺测行或扩大物理边界范围。

原生边已经有一个方向而局部连贯测量提出相反角色时，`coherent_exterior_flanks.py` 对该边的全部原峰
分别读取两侧确定在过渡范围外的原 RGB。两侧各取同样大小的原纹理核，按原峰完整物理区间、原 gap 和
横向半径内的最大可测斜率定位。源域不足会留下缺测。只有两侧原始及连贯纹理共同支持原角色，且完整
原测线按同一总体及空间多数规则闭合时，才撤销由局部过渡产生的相反角色。原峰、局部测量和其余独立
角色依据继续保留。

每个原峰只记一份两侧测量。单侧高度 `window+1`，切向宽度 `2radius+1`。一对费用为两次原 paired 核
及侧翼归约，按每个可观察的半窗分别计量，另按每个原峰预留 `512` 次规划访问和 `384` bytes 保留量。
完整边列表为 E 条、相反角色的原峰引用共 R 项时，额外预留 `8(64+16E)` 次边扫描，R 大于零时另预留
`3[128+48R×max(1,bit_length(R))]` 次原峰整理访问和 `4096+128R+64E` bytes 临时表。
构造及回读都计入原 Sequence 连贯角色费用。所有计划在像素读取前整批准入，当前侧翼 scratch 和完整
前缀共同记峰值。普通与开发报告从原峰、查询、两侧区间、量值、完整登记空间支持和工作量重放该反证。

同一 Sequence 原查询中的两个相邻原峰共享一个梯度采样像素时，可以改读两份原窗口的外侧纹理。
两个正反峰必须来自同一完整归一化信号和测量域，属于两份不同的原峰组，原梯度强度相同且达到门槛。
原梯度为 `I[x+gap-1]−I[x-gap]`，两峰相距 `2gap−1` 时共享一个像素；使用左峰的左侧和右峰的右侧原核，
原始与连贯纹理必须以原码值门槛支持同一方向。完整峰组账本包括未选入 raw 的组，身份重复或有多个可配对峰的
行计为未知。仅当一个峰是唯一已登记原生边的原点且达到原 secondary 门槛时，给该边的既有单角色解释补一份
方向票。全部原登记行仍在原总体和分区分母内，线域仍须贯通。每对同像素峰只支持一个原点的方向；照片配对、
序号和终端继续由各自证据判定。构造与回读各按全部 P 个 raw、G 个原峰组和 L 项原点引用额外计
`128(P+G+L)max(1,bit_length(G))`，同存临时空间另计 `256(P+G+L)` 字节；像素、拟合及保留几何沿用原账本。

`coherent_boundary_roles.py` 是上述完整 lattice 投票的共享 owner。Sequence 的单点模式和 Cross 使用
同一原窗口、全部原始 parents、原强度门槛、单一贯通 run、全局严格多数及至少两个区域各自严格
多数；同 trace 别名不重复投票，冲突拒绝整条新角色依据。`coherent_cross_roles.py` 在已登记
direct TOP／BOTTOM 上保存独立 `coherent_role_support`，原 `role_authorized`、原始纹理、区域数、
source-spanning 标记、位置和方向保持。原始角色未通过且没有条件 family 的原生线才能新增该证明；
它只补充本侧背景方向，不生成照片归属、序号、W／H 或自动批准权限。已有固定 H 的补边路径沿用
父边有效资格，明确保存推断 evidence 和原 parent IDs；推断侧不产生新的直接测量或原生 rank。
所有原竞争继续进入原 Cross 与完整窗口检查。

全源证明在原 canonical 注册后、source W 与 phase 工作账本冻结后、membership 之前建立；逐照片证明在全部原 scope
注册及 namespace 完成后统一预检，整批通过后才附加到完整登记结果。每份证明绑定原 query、完整
lattice、原 observation、完整 parent ID／标量／原生纹理和原物理直线域；只保存重放需要的标量，
不经证明持有 peak-search 数组。普通报告保留原 base 和工作；开发报告从完整原测量重放全部正负
观察及费用，再核验拟合和输出携带的证明。缺源、删负项、换 lattice、替换 parent 或费用不足均不能
以正证明摘要补足。报告 schema 为 178。

`template_photo_support.py` 在原生照片范围内独立复核同一 Cross 家族的空间与外侧纹理支撑。
范围只能来自本解释全部 requested Frame 已独立获权的原生 START／END，不能使用拟合 W、模板框、
候选 ROI 或 reference。两侧保留完整位置／方向区间和原生联合域，并在整个 TIFF 短轴上投影；
全部状态共同位于照片内部的交集才可接纳原纹理核。每张照片须有不同来源的完整边对，范围不得重复、
相交或缺员；Overlap 不使用该证明。Canonical 仅在 phase resolved 后建立，历史成员各自重建，
不能混用不同解释的照片范围。

每份证明保存原 query、完整 coverage、全部原 raw、Cross observation、原生长轴边及独立角色 fact。
每张照片均须有原注册 lattice 的三个局部区域、符合原缺测步长的单一贯通 run，以及正确外侧纹理
严格过半；未知与平票继续占分母。整段原生家族的全部物理约束保留，不为某张照片选取有利 raw 子集。
成功后仅新增 scoped `photo_domain_support`，原 `role_authorized`、原整源区域数、连续性和 family 竞争
不改写；Cross 在同一解释内消费该空间／角色依据，其他原生证据和最终输出检查继续独立生效。
它不授予长轴 rank、照片序号、终端或跨解释 winner。普通报告保存所消费的证明，development 报告
从完整原登记账本重放整批计划、每份正证明及全部未通过观察，拒绝删成员、改核或以证明自授原生资格。
完整历史复核在计划整批原测量前，先检查本成员的全部绑定、同角色独立坐标事实与 Overlap。
前置缺证时保留该成员和全图 Cross 复核，该补证阶段未启动。角色检查的上限由角色数、直接事实数及邻接关系数
计算，计入本成员的 `cross_photo_support_role_check_bound`。前置通过后，使用剩余额度执行原整批计划。
开发报告以同一历史成员输入重放检查和费用。

原全图 Cross 不能完整获权，或原完整提案未通过固定窗口预算时，resolved phase 可另建立
`PhotoFrameCrossCollection`。尚有竞争但保留 best 的 ambiguous phase，在原 Cross 或固定窗口预算
仍未通过时，也可在全图求解结束后用剩余共同预算为该原解释建立完整候选。只有定位歧义、短轴与原窗口
预算已通过时，不重复该测量；生产与报告重放共用 `photo_frame_collection_required` 核对启动及缺失账本。
Collection 的 `interpretation_scope` 明确区分 `resolved_phase` 与
`retained_best_review`；后者只提供人工检查方案，不确认 phase、照片序号或跨解释共同输出资格。
父校验和输出重放从原 phase 状态及原 best 独立重建此 scope；删改 scope、借用其它解释或将其选择为
canonical 输出均拒绝。Unresolved、phase／Cross bound-exceeded 不触发该追加候选流程。
Native best、逐照片成员及报告 outer 重建复用同一 `best_placement_lattice_authority`：未确认解释还须原
candidate projection 和 direct-role authority 各自通过；不能只因 lane 存有 supported lattice 就移入当前提案。
原始 registration 只保存测量事实，仍可在后续 phase 降级后保留；它不承担输出 scope 的权限。
优先由本解释
获权的实际原生边决定；仅缺一侧时，另一侧必须是独立原生坐标，补边 W 只能来自本解释其它完整照片的
`INDEPENDENT_COMPLETE_FRAMES` authority，或同一解释已完成原始证明的 `CONNECTED_COMPLETE_FRAMES`。
后者只允许其它完整 Frame 的原生测量 hull，待补 Frame 不得出现在 supporting Frame 账本中；
使用原 authority 的完整 W，不使用较窄的 fitted／consumed W 或已推导 model role。
`RECONCILED_DIRECT_CONSTRAINTS` 已保存独立完整 Frame 分量时，也可由该分量的完整原生 hull 建立同一
测量域。原输入轴不得已受观察收紧，全部 donor 原角色和当前角色均须宽度独立；当前 donor 的
身份、evidence group 和 native full 坐标逐项重绑，待补 Frame 不得属于 donor，另一侧实际原生边也
不能依赖 W 排除材料竞争。原 reconciliation 必须仍 supported 并匹配当前解释；不能以分量覆盖冲突。
该路径只使用完整分量，不使用较窄的 reconciled W，不重选 donor，也不赋予新的 W authority。
全部原生边方向与原始物理线族仍需足够，保留弱边的全源投影只会收紧共同测量内部；缺方向或
原生资格时拒绝整批，不填造方向或删除观察。分量投影和独立性在同一不可变快照上复用，原预算保持。
共享 separator 的相关性保留，不增加独立票、rank、照片序号或原生坐标权限。
格式 W、Grid、自身单边或另一解释的 W 均不能补足范围。
两侧完整位置／方向边际和联合域在整个 TIFF 短轴上投影，全部状态的严格内部交集才可接纳采样核。
全部 requested Frame 必须同时存在、互不相交且无 Overlap；不接纳成功前缀。

原生范围不足时，`template_lattice_photo_domain.py` 可为原 `DIRECT_ROLE_SYSTEM`、rank 3 解释建立有界
测量范围。全部 anchor 均有独立坐标及原联合域时，复用该解释的完整模型区间；实际边继续投影完整原生
线族，由本解释实测 W 推导的 opposite 另保护同一 native parent 的完整线族与完整 W。该范围不提升模型边
的角色、rank、照片序号或终端权限。

原直接 lattice 不具 rank 3 时，已独立闭合的 `CalibratedNominalGridEvidence` 可通过
`CALIBRATED_NOMINAL_GRID` 提供同一逐照片测量域。原 phase 须为 resolved 且通过实际照片范围的
Cross support 编译。全图存在未闭合的 conditional family 时，沿用早期逐照片登记分配原共享预算；
其它合格请求可沿用全图 Cross 后的剩余预算。原有 native／direct／ordered 路径优先，原路径空域或缺证
不被覆盖。
原 fit、校准状态、全部 anchor 对应、Grid evidence 及完整角色区间逐项绑定。每个原 phase anchor 必须
具有宽度独立的坐标权限和完整原生线族；partial、仅 outer、Contact 反角色或借 W 排除竞争的 anchor
不能提供该范围，已有 bound 边缺方向时仍整批拒绝。不借用依赖 Cross 的最终 Grid 输出权限。
该 Grid 的区间位于共同 reference，不能当成全高度坐标；未观察边按原 4° 测量上限在整个 TIFF 短轴
保守外扩，弱原生边继续取完整 hull，已有同照片 native±W 推导保留原父线族。不跨照片平移 anchor
斜率，不重解 Grid，不新增像素、phase seed 或独立 rank。全部 requested Frame 的内部须同时非空且
互不相交；原查询的全部入域峰共同进入剩余登记、membership 与 Cross 上限。
新范围只允许补做短轴测量，最终全部成员、共同窗口、预算及 Gate 继续独立核验。报告 namespace
与原 direct lattice 分开，并将校准状态、Grid evidence 和原 phase 状态纳入 scope identity；父状态
有变，即使 prior 与 anchor 名单相同也不能复用。元数据、原生顶点和整批范围在构造前按原资源池预检；
普通与开发报告重建相同完整父项，不允许以较小子集或成功前缀恢复输出。

存在未独立获权的 anchor 时，`ORDERED_NATIVE_BOUNDARIES` 只用其余真实坐标的完整边际／联合域、原
格式完整 W prior、原照片顺序及非重叠解释建立范围。不使用拟合 phase／pitch、模型坐标、partial separator
位置或 local delta；照片间隔的下界为零、上界不设限。每个角色取所有真实 anchor 推出的必要界；任一角色
仍无界或矛盾则整批不可用。非重叠是原离散解释的条件，不能将此范围改称独立拓扑证明。未知边按原 4°
测量上限在整个 TIFF 短轴保守外扩，弱原生边只与该范围取 hull，不能缩窄。最终 phase、全部成员的边界
资格、邻接、内容、预算与 Gate 仍须完整通过。

已闭合的 phase 若仅因原生顺序无法给出有限的末端范围，可用 `DIRECT_LATTICE_ENVELOPE` 编译逐格测量。
原 rank 3 系统的每个参与坐标仍须有独立原生权限。将全部约束的完整区间和残差通过同一线性估计投影到
各角色，恢复实际间隔前缀，再与原 placement 全部角色范围取并集外包。未参加 rank 的弱原生边继续保护，
同一照片的原生推导及全短轴方向保护沿用原合同。逐格范围预检同时计入 rank 3 估计、所有角色对完整约束
的投影和间隔前缀访问。测量域不提供新的序号或边界资格，已获资格的边须在同照片输出中单独复核。

全图 canonical tracker／fitter 冻结后，若 resolved phase 或带 retained best 的 ambiguous phase 下仍有
未完成归属的 conditional family，且原 runs／solver observations 未超界，先登记全部独立照片视图，
再让全图 membership 使用剩余共同额度。歧义解释的原始登记仍不确认 phase，后续只按同一
`retained_best_review` 权限消费；不能等全图耗尽共同额度后才为同一原始事实登记。
`PhotoFrameCrossRegistrationStage` 只保存原始登记事实，不求解 Cross 或授予输出资格。全图归属、粗测
关联、连续性、局部精修与全图 Cross 随后沿用原 owner；需要逐照片输出时复用已经冻结的 registration，
仅执行剩余 Cross assessment。最终 phase 被后续检查降级时，已发生的原始登记仍保留，不能恢复最终资格。
初始 `fixed_template_mismatch` 与后续 Cross 支撑域无法组成时的 `cross_support_domain_unavailable`
分开记录。后者保留先前实际发生的登记；前者不能因保留了诊断 fit 就被误认为已经执行早期登记。

`PhotoFrameMeasurementView` 只分区原已完整登记的 TOP／BOTTOM query，不读取新像素或移动 search、
归一化、峰、纹理核和来源。同一组照片视图对每侧未裁剪的原父项只校验一次全部纹理核，逐视图核对
相同父对象、源尺寸与当前照片范围。独立构造的视图自行核验完整原父项。某照片接纳的原 lattice
trace 上全部原峰都进入原 tracker／fitter／family owner，重新建立该照片的完整 canonical 和
conditional 竞争。原全图家族、粗测 side 义务和全部原提案
继续保留。新 binding 使用显式 `measurement_scope_id`；无 scope 的全图 Cross input 拒绝局部证据，
局部 input 也拒绝不同照片的 trace、binding 或 scope。局部可组合性不能反向把全图线段宣布为真实边。
每个 scope 保存原 query、原生边及角色 fact、完整 trace lattice；新增原始点引用保留原身份，派生观察
使用单独命名域，不消耗原全图观察序号。

原生 `PhotoBoundaryObservation` 转为 `CrossRoleBinding` 时，统计 `coordinate_interval_px` 与
`fit_interval_px` 保持；`full_interval_px` 同时包住原统计位置和原 `physical_line_region` 在同一
lane reference 上的全部顶点投影。不能先以较窄统计截距完成 H sweep，再让原物理范围只参与晚期保护。
投影保留位置与斜率的相关性，不把两个独立边际重新组合；原 raw、角色、方向、scope 和 family 均不改。
没有原 joint 时不制造新的范围；已有手工或 coarse binding 不由此重建。扩大必要相容范围不代表
边对已同状态闭合，后续方向、纵向资格、完整物理保护、竞争和输出预算仍须分别通过。
显式 `RETAINED_REVIEW_STATISTICAL_FIT` 的位置投影继续读取统计 fit；原域内 raw 保护仍保留，
不能因 native full 已补齐就把物理范围误当成该 Review 模式的拟合代表。

局部追踪还分别消费原峰的正、负极性，避免邻近且反向的两条边在混合最近邻中相互截断。
`photo_frame_polarity_tracking.py` 保留完整混合追踪结果；只追加同极性、全部原点同时通过原 gradient
和 secondary 门槛、覆盖三个局部区域、单一贯通且到达原局部 lattice 两端、正确背景侧严格过半，
并有完整原生直线域的 region。完全相同的原点集合不重复登记；零极性点仍保留在原混合输入中。
追加 region 与原 region 一起交给原 Cross fitter／family；共享 raw 继续表示相关证据，完整并集及
同 trace 竞争仍由原 family owner 检查。极性不授予照片身份、角色、序号或 rank；原生边及整个 scope
仍须独立通过所有配对、方向、H、输出和安全检查。此步骤不读取新像素、不移动核、不改变阈值。

`native_photo_peak_association.py` 另消费同一完整照片视图中逐点达到原 gradient／secondary 门槛、
原生背景纹理确实支持正确 outward 侧的正／负峰。每个实际原峰保留原身份、坐标和 physical interval；
局部 trace ordinal 只由完整原照片 lattice 重建。`physical_trace_association.py` 对这份独立数值输入
复用原有完整极大路径搜索，要求同极性／背景侧、原连接与缺测规则、同一完整物理直线域，以及三个
registered 区域各自的严格 trace 多数。分母不因弱点或缺点缩小。它不消费候选、格式 W/H 或已选窗口，
不以采样网格、分数或某个可行代表代替全部极大路径。

原连通组每条测线只有一个峰，前缀全部相连而最后两个相邻原峰互不相连时，所有完整路径最多包含其中一个。
各自保留完整前缀仍满足三个区域的原配额和连续性，且共用前缀按原物理域裁剪后两个分支都通过独立闭集核验时，
可直接登记这两条极大路径。路径数量、原峰、闭集和上限保持，费用计入一次前缀和两次后缀的实际计算。

原混合及 signed 观察完整保留，只按完全相同的 raw 集合去重；新增路径仍须原完整连续性与两端覆盖。
路径的完整 raw 和数值工作保存在 `NativePhotoPeakAssociation`，随后交给原 fitter／family owner。
每份新路径还须由一份同照片、非 conditional、角色获权、三区域、贯通且有原联合域的 canonical
原生观察覆盖：其原始点是路径的子集时，观察的物理域保守包含该完整路径域；不将此包含关系当作
完整并集的身份证明。原 canonical 完整并集合并仍按原 owner 核验。其余路径未登记或未覆盖时，
整批为 `peak_registration_unavailable`，拟合失败不能当作原始路径的物理排除。
第 8 节的 `CANONICAL_COVERAGE_RETENTION` 保留已独立获权的原生覆盖 core；完整并集数值成功
不再自动消费仍承担完整路径覆盖义务的原成员，缺少原 core 时不能借此取得登记资格。
数值超界或路径物理域无法物化时为 `peak_association_incomplete`，不使用成功前缀。
新增事实不授予照片身份、序号、rank 或输出资格，全部 Cross 成员、H、内容及窗口预算继续独立判断。

全部原数值关联已完整结束且整批资源准入通过时，单张照片尚缺上述独立登记覆盖，不中止其余照片的
登记与有界 Cross 评估。`peak_registration_unavailable` 阶段必须保留全部 requested 照片的完整登记、
membership、连贯角色投影及费用；任何资源或原数值搜索未完成仍整批终止，不能用该状态包住成功前缀。
未覆盖照片的 Cross 拟合仅作诊断，其 `member_fits` 始终为空；整批仍不 complete，不产生完整共同输出
或自动权限。其它独立闭合照片的完整边对可按原 donor 规则供实测尺寸 Review 使用；原解释、全部保护、
单照片一份／多照片至少两份独立 donor、统一尺寸及逐格预算要求保持，不借其它照片补足未决路径的
身份或连续性。

Broad 公共入口仍只接纳真实 `BroadMaterialTraceObservation`；它与原生照片适配只共享上述纯数值搜索。
`PhysicalTracePeak` 是原始数值的具名副本，既不是 Broad 对象，也不具有材料或边界权限。Broad 原对象
不复制，原搜索、排序、工作计数与上限保持；Photo 编译副本和新增工作由自己的原预算 owner 单独计量。

同一 scope 的直接上下边均有原联合域、三区域及完整贯通连续性时，原局部方向闭合负责这对边的方向。
局部统计方向不相交时，先使用既有完整物理方向的相容性检查。两侧完整方向仍不相交时，仅完整获权的
同照片直接原生 `APERTURE_PAIR` 可建立 `IndependentNativeCrossDirectionProof`：各自保留原位置与完整
统计角度、原始及有效 joint、全部 raw，在照片左右边完整范围的外包跨度内证明两侧始终严格上下有序。
跨度只按真实 TIFF 源界截取，不能使用较窄采样内部或 trace 范围；没有新像素、拟合或角度自由度。
证明保存各侧保护 hull、原 scope／序号／source／轴／reference 和完整父几何摘要，不合成共同角度；
`selected_direction` 与 parallel interval 均为空。CrossFit 重放原父几何，完整 Frame owner 再绑定原 scope。
原整源粗测方向完整保留，但不以整源统计方向否决已独立定位照片内的完整局部边对。缺侧、条件家族、
推导边、coarse 升级、范围不同、支撑不足或缺联合域时不适用；全图及 enclosing support 保持共同方向
要求。证明不授予角色、H、序号或自动资格，仍须原配对、固定 H、完整竞争及固定输出窗口预算通过。
部分长轴角色仍须取得原 aperture-domain 权限，不能借此跳过其共同方向与完整物理投影检查。

Top/bottom observation 的局部线段先保持独立。方向相同、坐标接近、残差较小或 trace 较多都不足以
证明多个 fragment 属于同一物理 side track；必须有 source-spanning 连续性，或明确的空间连接和
独立长轴支持。

### 6.5 Content observation

内容层保存二维占用单元或连通区域，只作 negative veto。它不能移动边界、选择 winner、创造
placement、平分照片或把内容 bbox 当 crop。角落擦边、锯齿、尘点、黑片和低纹理保持中性；只有
可靠二维内容连续跨过完整输出边界时才否决。

## 7. Sequence phase、pitch 与偏差

Sequence 在方向规范化长轴上使用固定 lattice：

```text
role = phase
     + slot_index × source_pitch
     + local_prefix[slot]
     + (W if END else 0)
```

这条 Grid 是 placement 的唯一主生成模型，不是 detector 失败后的 fallback。零偏差状态由 format 的有界
`W/H/pitch` 先验、`local_delta = 0` 和 normal adjacency 组成；像素观察随后收紧 source W/H、确定
absolute phase、保留直接 START/END 的 native coordinate，或给某个 adjacency 增加一次 local advance。
Grid 始终可以生成一个待检验的默认 placement，但它不能仅凭自己取得 `approved_auto` 权限。

`PhaseSourceDomain` 由已登记 measurement field 的实际整数 TIFF extent、lane sampling authority box
与长轴方向构成。原 holder 范围筛选失败时，源域几何可保留真实源边截断的解释。全部内部角色须在
lane 连续域内，越界仅允许发生在首 START 或末 END，且对应真实 TIFF 外缘。每格须有正向跨度与正的
可见交集。独立源截断 Review 池使用该几何分类，canonical competition 继续核验投影前的原 holder 范围。
原始片夹范围和真实扫描可见域分别记录。仅在下述填充垫证明或 `template_scan_sequence.py` 的完整原图片头与
扫描末端证明成立时，才可在原范围筛选之外核验相应的实测排列。保留原始越界及其全部保护义务。

全幅单 lane 可以在真实 TIFF 末端测量扫描填充垫。完整末行与两侧原生 RGB 为同一常量，原列连续后缀
与真实源外缘连通，至少两个独立横向区域有同号的二维纹理支撑一直抵达填充垫前沿。横向测量区间由原
enclosing tracks 的完整观测方向和原粗测范围确定。两侧探测、实际追加读取、签名纹理和填充前沿均保留
工作与证明。设横向源宽为 T，读取深度 D 为 16 个已注册内容测量单元，预留 `16T` 探测访问与每侧
`256DT` 测量访问，实测 scratch 上界为 `128DT + 65536` 字节，另计同时保留的来源与记录。

若原 fit 仅有一个未绑定的真实源末端越界、其余原生角色在同次投影保持一致，且同源至少两格完整原生
宽度和该格另一端能证明完整照片末端在 TIFF 域之外，已有的原图填充垫可支持该候选进入正式位置竞争。
投影前后须通过残差检查，投影后的 holder 范围须通过常规核验。原 holder 结果、完整竞争、原生尺寸与
边界、实际源域、内容保护和逐格预算继续完整保留。普通报告回放物证与原投影，并标记正式资格所用的
原成员序号；开发报告复核原查询、原边、分隔与资源预留。填充垫前沿只证明可见影像的终止，实际采样
仍使用真实 TIFF 域。

- 连续小误差保存在一个 placement 的区间中。
- 不同 ordinal mapping 或相隔明显的 phase 是离散 placements，保留 winner/runner，绝不平均。
- 两个 residual-compatible、已获准参与竞争的解释若具有不同 Contact/Overlap topology，支持数、
  coverage 或残差分离不能取消其中一方；完整竞争扫描同样保留该反证。只有原权限与物理检查排除某个
  解释后，才可按既有规则判断剩余解释；不存在物理排除证据时保持 `adjacency_topology_ambiguous`。
- 原生坐标获权、adjacency coverage 完整或 Contact 共用一条物理边，均不单独证明未绑定观察必属于
  某个照片 ordinal。把另一解释的角色映射或 source W 移入当前解释，不能构成物理反证。稀疏 Grid
  需要独立锚点与序号关联闭合；已有较完整原生约束仍须核验整组联合不相容，不能只比较代表点。
  每份竞争解释分别检查自身 direct-role authority、coverage、continuity 与 Cross 权限；`unresolved`
  只表示关系尚未闭合，不能当作已排除。预算通过同样只证明给定解释下的误差边界，不证明 topology
  正确。跨 phase／topology 的共同输出须满足第 10 节完整竞争集合合同；仅一对保护范围能放入固定
  窗口是必要条件，不授予共同输出权限。
- Holder 长轴中心不参与 phase。省略 count 也不提供居中权限。
- Format/count 可以定义尺子的刻度和 ordinal，但不能知道尺子应放在 TIFF 的哪一个像素；absolute phase
  必须来自直接 outer、START/END 或其它独立 anchor。
- 已绑定的直接角色在最终 placement 中保留自己的 native canonical coordinate、完整 observation interval
  与 observation identity；固定 Grid 只组织 ordinal 并补齐未观察角色，不能覆盖直接位置。
- 全局未知量固定为 `(phase, W, source_pitch)`。每条已绑定直接 START/END 形成一行带 observation
  provenance 的线性约束；外部直接 phase、共同 W 或 pitch authority 也只能各形成自己拥有的一行。
  `GlobalLatticeAuthority` 保存全部约束与矩阵秩，只有 joint rank 为 3 才表示三个未知量独立闭合。
  Raw edge 数、同一位置的重复支持和连续缺失 adjacency 数都不是闭合证明。
- 已经 `RESOLVED` 的 phase competition 若携带 supported `GlobalLatticeAuthority`，
  `template_feasible_geometry.py` 必须把同一组 direct-role/absolute-phase 约束加入现有低维联合可行集合，再
  投影每个未观察角色。不得把 phase、W、pitch 和 local delta 的独立边际端点拼成一个无法同时发生的最坏
  状态，也不得因此修改任何直接角色的 native coordinate。Report/Debug 在
  `JointPlacementEnvelope.sequence_constraint_basis` 中区分 `global_lattice_authority | model_intervals`，并
  保存实际消费的 constraint identity。
- `discrete_phase_ambiguous` 或 `adjacency_topology_ambiguous` 的 retained primary/runner 可以分别消费自身 supported rank-3 约束，
  条件是该 fit 的 candidate projection 合法且当前 direct-role authority 为 supported。这是“给定该离散
  解释”的条件几何，不证明解释正确、coverage 完整或具备输出资格。Primary 复用最终 authority；runner
  从自己的 binding 和原登记事实重新评估，不能复用 primary 的角色 ledger。只有 source W 与 runner 的
  placement identity 匹配才参与其 direct-role 评估，否则同时去除独立 W 的 rank 输入。每个 fit 仍只做
  一次既有联合 footprint projection；交集为空时保存该 placement identity 和 typed unavailable，不退回
  更宽包络。原 phase status/failure、离散身份和竞争顺序不变，eligibility 仍被阻断。
- 其它 unresolved/conflict 状态、失败的 candidate projection、direct-role 未闭合或 rank 0–2 继续使用
  原模型包络；不得借条件几何掩盖已知反证或冒充 full direct closure。
- Rank 3 直接坐标系统由 `template_phase_fitting.py` 在同一个连续 placement 内联合拟合
  `(phase, W, source_pitch)`。同一次最小二乘分解同时取得秩和无约束解，后续有界求解复用该解；
  straight rows 不满秩时仍按原顺序检查全部 matches。实测正分隔使保留方程的 pitch 系数全为零，
  且 W 系数不全相同时，固定已有 pitch 代表，在编译 W、phase 与 `pitch-W` 约束内联合拟合 phase 和 W。
  `direct_width_at_fixed_pitch` 只记录数值代表。原 pitch 完整区间继续传播，Grid、直接约束秩和原生保护继续独立核验。
  其余低秩方程沿用中位 phase。已有分解结果优先复用，两行时至多新增一次固定大小的最小二乘分解。
  每轮 matching 在数值拟合前核验相邻 END/START 的完整位置范围：两端必须有同一 reference 的
  原生 line evidence，且非显式 Overlap；只有最大可能 signed gap 仍小于原 `-1e-7 px` 数值边界，
  才判定该组合不符合当前 normal 顺序。两端都是 required 时拒绝本 seed；只有一端 required 时保留
  required 端；两端均为 optional 时都不选，不能按距离或支持度猜哪一端正确。未知 reference、不同
  reference、跨零或零附近范围均不作这项筛除。注册观察及其它 seed 保持，显式 Overlap 继续由原 owner
  核验；该检查不宣称物理边不存在，也不创建或批准另一种拓扑。检查复用已有排序 tuple，以有界角色位图
  标记结果，每轮增加 `O(R)` 扫描和临时引用，不跨 seed 保存，不增加匹配轮次、拟合、LP 或像素查询。
  同一 Frame 的 START/END 在上述顺序检查前核验完整原生宽度：两边必须有同一 reference 的 line
  evidence；按 source direction 求完整边际差，仅在它与原 compiled physical W 超过同一 `1e-7 px`
  数值边界仍不相交时，认定这份同 Frame 配对不可能。不得用统计 fit 区间或较窄 source W 代替。
  两边均 required 时拒绝本 seed，仅一边 required 时只退出 optional，均 optional 时都不选；原观察、
  角色许可和其它 seed 保持。不同／未知 reference、范围相交及数值边界附近不作筛除，后续资格与保护
  检查继续执行。该检查覆盖 required 已占一侧和无完整 pair 时的单侧匹配，避免不可行的补边拉偏原
  seed。两项必要条件连续执行各一轮 `O(R)` 扫描，后一项使用前一项的结果；位图不跨检查保留，
  筛选 tuple 沿用原 matching 引用上界，不跨 seed 缓存。不增加候选、匹配轮次、拟合、LP、查询或缓存上限。
  Relation realization 只更新几何位置，不改变 measured-gap 系数；相邻 matching 的完整 role/anchor
  tuple 相同时，当前参数已是同一系统的解，直接结束该 seed 的 matching，不再次求解。
  已有满秩有界解时直接返回该解，不再计算随后被覆盖的中位 phase；
  中位估计仍受原 phase 区间约束。无约束最小二乘若落在已编译的 phase、W、pitch 与
  `pitch-W` 全部区间内，记录 `direct_least_squares`；若只越过这些硬区间，求解器在同一可行集合内取得
  最近的 `bounded_direct_least_squares`，不能把 W/pitch 整体退回 catalog 中心后继续沿用不相容的
  phase。原始无约束解在边界吸附前后均已满足 phase/W/pitch box、只越过 coupled gap 时，跳过必然
  返回同一解的 box 求解，直接求原 gap 边界面；由吸附才进入 box 时仍重新优化其自由参数。
  边界吸附、硬区间与参数依据不变，不跨候选保存拟合结果。
  Gap 退化为单点时，仍在原代数面联合求解 phase／W，并由 `pitch=W+gap` 构造机器代表；浮点加减
  不能精确回减时，联合求解和 seed 准入使用同一构造关系核验。原 gap 区间保持单点，`nextafter`
  只处理非退化区间的边界。
  低秩初始代表同样必须位于该单点约束面；独立 W／pitch 中点不满足时，只以原 pitch 构造
  `W=pitch-gap` 并严格检查原 W 区间，不能增加 W observation、rank、宽度范围或删除 native binding。
  同一离散 placement 经候选无关 source pitch 或 local advance 重拟合时，报告保留该连续
  lineage 中约束最强的一次参数依据；只有 template 身份、ordinal offset、phase 区间及共享
  observation-role 映射一致才允许继承，runner 之间不能串用。区间不会扩张，直接 role 的 native
  coordinate 也不会被拟合值覆盖。Source W 可以测量并收紧 retained fit 的连续 W，其消费不授予离散选择
  权限，不能改变 lineage、ordinal、winner 或 runner。受约束后仍存在另一离散
  ordinal/edge 解释时保留 runner 并产生 `discrete_phase_ambiguous`；连续最小二乘不能充当 best-score。

初始 optional matching 从原登记输入编译聚合坐标的可能位置上界：首 START、内部 START、内部 END 与
末 END 用四个固定 bit 表示，不展开 observation／role 笛卡尔积。材料两端保留相应内部位置，outer
只保留其原边界身份及对应末端；Contact／Overlap 保守保留内部可能性，不因此取得新的聚合坐标权限。
只有同一原走廊内已经存在 observation-intrinsic 坐标，且原 residual／角色 hint 门槛均通过时，当前位置
不可能获权的纯 cross-height aggregate 才让位，避免较近的粗测先占位、随后被投影删除而遮住原生边线。
这不是强度或距离排序的新加权；其它原生弱线、所有 required seed 与原始登记反证完整保留，可能位置
上界不授予坐标、ordinal 或 rank，最终仍由原 direct-role owner 逐项核验。缺少登记测量或已有
phase-anchor ceiling 时不启用该初始筛选，固定 mapping 不据此扩权；跨 pass 的输入变化须重新编译。
新资格编译和 fact 字段以 `1024+304N` bytes 计入阶段峰值，N 为原完整 observation 数；拟合前与原
数值缓存共同核验固定 32 MiB allowance，不增加查询、seed、拟合 pass 或 LP 上限。

初次 seed 拟合的终端 outlier 筛选使用当前几何的 `max(3 px, 3.5% W)`。剔除后重拟合必须再次核查
同一阈值，直到保留子集闭合；每轮只能删除原 optional binding，不重新匹配已退出的 identity，不改变
required seed、投影权限 ceiling 或 template 的硬区间。Optional 联合拟合若使 required 越界，至多一次
以原 seed 的 W 中心、pitch、同一 relation evidence 与全部硬区间独立拟合 required 集合；required
自身仍不相容时拒绝。否则只从当前匹配集合删除与该定义模型不相容的 optional，再沿原终端闭合。
不能恢复已退出的 optional、引入新 binding 或继承被撤销联合拟合的参数依据；完整 observations、
material 与投影弱线反证仍由原权限 owner 核查。此后再丢 required 或无可删除 optional 时拒绝。
Matching 最多 4 次；若初始匹配数为 M，每次终端重拟合至少删除一个 binding，因此最多 M−1 次
子集求解，定义模型至多另求解一次；最多 M+1 次子集扫描。每个 seed 的 `_linear_fit` 上界为 `R+4`（R 为已编译 role
数），完整 pass 仍受原 seed 和 role 上限约束；求解处理最多 R 行，N_seed 份候选的工作上界为
`O(N_seed × R²)`，N_seed 不超过原 `H × max(6,R)`。
不增加 seed、role lookup、TIFF query 或 retained runner；投影的获权 anchor 全部属于 required，不能
借该筛选删除已授权坐标。循环耗尽后不可能有未核查子集：每轮严格缩小，空集会立即拒绝，非空闭合集
会立即结束，不截断候选前缀。

每次直接或 calibrated Grid 重拟合后，residual compatibility 都按当前 `PHASE_ANCHOR` 的 native coordinate
相对当前 model role 的绝对残差均值重评，阈值保持 `max(2 px, 1.5% W)`，只吸收既有数值 epsilon。
不能继承旧几何的合格或不合格标志；`LOCAL_REFINEMENT` 不参与该全局均值，也不按 evidence group 去重。
Report/feature 的总 residual 仍保留自己的既有口径，不拿包含 local 的总量替代 phase compatibility。
晚期直接投影没有新一轮离散竞争来隔离不合格 refit，因此输出仍超过该残差上限时记录
`refit_unavailable`，不能消费 `projected` 的 eligibility 或 rank-3 联合包络。投影前已经定位的原 fit
继续作为诊断几何，原退出 binding、失败原因、Review 与候选次序保留。

Production phase competition 在离散比较前，对每个去重后的 bounded candidate 对称执行
`DirectRoleBindingAuthority` 和 `PhaseCandidateAuthorityProjection`。`contradicted` 表示直接物理反证，
始终终止该解释；`unavailable` 只表示某个被绑定像素线没有 native-coordinate 权限，因此先把这些 binding
投影出去，再判断剩余直接坐标能否独立承担同一个离散解释。投影只允许使用原 candidate 已经绑定且获得
权限的坐标，按原 template、ordinal、relation evidence 和完整硬区间精确重拟合；不能改变离散 identity、
读取新像素或创造新的 ordinal mapping。若直接坐标不能闭合全部连续参数，唯一
`CalibratedNominalGridAuthority` 可以在同一离散 identity 内补齐默认角色；这不是 direct evidence，也不能
覆盖任何已授权 native coordinate。

唯一映射到当前 ordinal 的直接 separator 可以在这一步追加两侧 native endpoint，并产生
`direct_separator_refit`。重拟合前已经属于 `PHASE_ANCHOR` 的 endpoint 保持原权限；新追加的 endpoint
只能成为 `LOCAL_REFINEMENT`。原 phase anchor 与显式
Contact/Overlap 必要绑定共同形成 `phase_anchor_authority_ceiling`；separator local refinement 不得新增
全局 phase anchor、constraint rank 或无关 role binding。它只让同一候选的局部几何服从已经登记的直接
gap；任何越过 authority ceiling、改变 ordinal/template/relation evidence 或丢失原 phase anchor 的结果都以
`fixed_template_mismatch` 终止。
实测 gap 的完整区间必须严格为正才能构造 measured separator relation；包含 0 的材料观察保留在
原 ledger，由既有 continuity 合同报告未解决，不能当作 positive advance 或伪造 Contact。
全部已登记关系均为实测 separator 且已有两个以上原 anchor 时，重拟合把完整原绑定另作一个 seed，
沿用同一 phase authority 和实测 gap。它与普通 seed 分别拟合，不能因初值相同而合并各自的必选角色。

投影后的 candidate 重新按 coordinate identity canonicalize，再与全部其它 eligible candidate 对称竞争。
同一连续 placement 的互补直接证据仍可合并，非等价 projected/unchanged placement 仍保留 runner。
原弱线只保存在 projection provenance；它不能继续拥有 phase、收窄 W、提高 constraint rank 或消失于
Debug。投影出去的弱线仍是 counterevidence：它的完整位置区间必须与投影后同一 role 的完整模型包络
相交；不相交时，校准 Grid 路径产生 `calibrated_nominal_grid_conflict`，direct-rank 路径产生
`direct_lattice_conflict`，不能以“没有坐标权限”为由静默删除。反过来，已经获得坐标权限的
`LOCAL_REFINEMENT` 在 direct-rank 重拟合后仍须保留 native binding 和完整区间，不能因它不增加 global
rank 而消失。Local relation 或 source-W pass 较晚追加 binding 时，当前 lattice 仍由同一个
`PhaseCandidateAuthorityProjection` owner 再评估；已选定 candidate 的 direct-rank 路径先让独立 source W 尝试闭合
opposite，只有该权限仍不可用时才投影晚期弱线，不提前删除可能获得 source-W 权限的 native edge。整个
过程不新增查询、候选或 detector。若所有
解释都终止，最佳原 candidate 只作为诊断几何保留，并以 projection outcome 说明首个缺口，不得退回
residual、support 或 Grid 强选。

更高独立位置支持的反证解释若与首选不是同一连续 placement，或 pitch 区间不相交，仍占用原 runner
槽并阻止唯一胜出。反证包含 residual-incompatible 解释，以及全部 native role 已获权、没有退出 binding
却与校准 Grid 联合约束冲突的原解释；后者保留已获权坐标对校准模型的反证，不以弱线增加支持数。
规则同时检查 eligible 与投影已终止的原 candidate，并沿用原 rank；终止解释保留原失败 projection，
不取得 eligibility。其它 raw-compatible terminal 不适用此规则；支持数不严格更高、同一连续 placement
且 pitch 相交时，也不能替换已有 runner。
不增加候选、槽位、拟合或查询，扫描仍受原 bounded candidate 数约束。

投影 owner 的身份账本包含全部 registered facts；初始 phase seed 的 `support_fraction >= 0.35`
筛选仍只决定搜索资格。已经绑定且由 typed authority 获权的局部坐标，即使采样占比低于该门槛，
也不能被误报为 unknown edge。Grid 约束继续只消费原 `PHASE_ANCHOR`，direct-rank 重拟合后沿用
原局部绑定恢复 owner；完整账本外的身份仍是错误，未获权弱线及其完整区间反证照常保留。

`discrete_phase_ambiguous` 与 `adjacency_topology_ambiguous` 均对已保留 primary/runner 作局部边界补全。两份 fit 分别调用同一个
local owner，只补原本未绑定的角色，不改变已有 binding、全局 anchor 或候选顺序；各自使用 template W，
不能共享 selected source W。新增弱线分别进入原投影 owner，保留相同 template/ordinal/phase-anchor ceiling
及退出线的完整区间反证；新增 material 硬反证写入该候选的 `direct_role_contradiction`，不能沿用旧的
eligible projection。候选级失败、direct-role 与 global-lattice 事实仍按各自 binding 计算，整体保持原有
歧义、空 winner 和 Review，不在这一流程中晋升 runner 或重新排序。

同一格的两条长边均未绑定、且拟补的两条原生直测线都无独立坐标资格时，宽度相容只能提出边对。
在既有候选全集上完成唯一性检查后，两边至少要在两条不同位置的原测线上同时出现，才能确认
共同观测范围有实际跨度。两侧测线范围重叠、仅同一条测线命中或同一位置重复命中，均不足以补边。
整对仍在原始观察中保留，不另选其他组合。共同跨度本身不授予独立坐标或分区资格。
已绑定边、独立坐标、成对分隔材料、完整投影及原有竞争检查保持。首选、备选与历史成员使用
同一核对。直接边借用原测线坐标元组。报告 schema 为 320。

相邻两格的外侧边都已绑定、两条相邻内侧边均未绑定时，单边补全还须核对同一分隔带的顺序。
两次补边均已各自通过完整唯一性与宽度检查，若两条边均无独立坐标权限、来自同一未获整高权限
且只有一对端点的分隔组，并按过片方向恰好反用该对端点，则不能把两次试配共同写入 fit。
原始边和材料继续登记，两个角色保持未绑定，不重试、不换序，不回退已有绑定或成对补全。条件只限
这两次单边试配。已有实测分隔、接触、重叠、独立强边或候选本身的反序冲突仍按原流程核验。
仅在本格单补起边时核对一次，计 32，使用与整格共同测线核对互斥的每格 256 工作预留及现有分组索引。
不授予照片归属、投影、共同窗口或输出权限。报告 schema 为 321。

局部片基中心可扩展输出保护，不能补足原生边对缺少的照片宽度。原完整区间上的唯一性检查完成后，
按原观察身份取登记时的 `effective_full_position_interval_px`，包含已证实的连接约束与测量不确定性。
依过片方向求两侧之差，须与原格式 W 或已独立获权的源 W 相交。补一边、整对补边和原子分隔补边
均执行此项复核。原子分隔两侧有一侧无法与本格已绑定边配对时，整对不补。局部登记以外的既有锚点
沿用其原完整区间。失败只阻止这次补边，不能借此选出另一候选、删除反证、收窄保护或更改全局相位。
H 条登记的原始观察索引按 `2H` 计建表费用。历史成员通过 `DirectRoleInputPreparation` 核对同一登记后
共享只读索引，独立预留 `4096 + 128H` 字节，首次构造计费，逐成员记录访问。未共享时按本次建表计费。
R 个角色每轮增加至多 `64R` 次原边宽度核对工作。不复用成员资格，不增加原图查询、求解或候选组合。
报告 schema 为 306。

局部补全与投影结束后，`template_terminal_review.py` 只对仍为 `discrete_phase_ambiguous`、两份投影
均合格且投影结果和直接约束秩相同的已有解释核对首末格。两者必须使用同一模板，全部绑定恰好错开一格，
过片拟合、残差与覆盖相同，且没有已绑定的邻接关系。要求完整原图读区，无已登记的序号、分区、端部
填充、片基保护或内部起点约束。不能用这项核对覆盖已有事实。

按向片外的方向，已绑定的上一格边须与唯一的内侧暗带相接，至少两个独立区域有片基证据。
外侧暗带须唯一且三区均有片基证据，其外边到扫描端点已放不下一格。两带间距分别为正并受
过片上界减宽度下界约束。四面均须具有原线域、方向与角色支持。待核照片的两边与外带的外边
必须来自同一原查询，分别覆盖三区，原过渡方向和色调差须逐条一致。外边须覆盖全部测线。
每条测线还须在片内独立于边缘响应的位置测得梯度和纹理，保留宽核和过渡间隔。各项合并为一次
复核，不把同源像素当成多份独立观测。模型区间只检查对应关系，不提供坐标。

沿过片方向把每格起点表示为 `[a,b] ∩ [c-W,d-W]`。从上一格分别加过片区间，再用原起边收紧
`[a,b]`、原止边收紧 `[c,d]`，缺边不补值。每步两个区间均须非空，并将全片共同 W 与
`[c-b,d-a]` 取交集。各处过片量可不同。只有一个端点满足全部条件时，才把对应的既有解释与其
投影一起排在 Review 首位。保留原歧义、另一解释、格数、空白曝光和全部保护，不能产生 winner、
补写绑定、授权 W 或直接批准输出。两端都成立或都缺证时顺序不变。

H 条边、B 道分隔带、R 个角色、T 条登记测线和 P 条原过渡（含跨高度过渡）对应每次拟合至多
`4096 + 256(H+B+R) + 512T + 96P` 工作单位和 `16384 + 512(H+B+R) + 4096T` 字节临时空间，
分别限于 100 万单位与 32 MiB，超限跳过。核查失败同样计费，不追加原图读数。报告保留
`terminal_frame_review` 与跨轮累加的 `terminal_review_work_bound`，开发验证从原始过渡重放。

| bounded candidate 事实 | projection outcome | 离散竞争结果 |
|---|---|---|
| 全部直接 binding 均获授权 | `unchanged` | 原 candidate 进入竞争 |
| 原全局 binding 保持不变；唯一 direct separator 为当前 adjacency 提供两侧 native endpoint | `direct_separator_refit` | 原 anchor 保持原权限，新 endpoint 只作 local refinement；保留原 phase authority 后进入竞争 |
| 投影后每张 Frame 至少保留一侧直接坐标，且相关 evidence-group 去重后的 `(phase,W,pitch)` rank 为 3 | `projected` | 只以保留坐标重拟合同一离散 identity，再进入竞争 |
| 投影后存在完全未观察 Frame，或保留坐标 rank 为 0–2；有校准 prior、至少一个 absolute anchor，且联合有界解非空 | `calibrated_nominal_grid` | 同一 Grid 生成缺失角色；直接坐标保持 native，完整相关包络进入后续 coverage、反证与安全评估 |
| 上述路径没有 absolute anchor | `nominal_grid_phase_anchor_unavailable` | 终止；format/count 不能自行决定 Grid 在 TIFF 中的位置 |
| 上述路径没有当前 format 的合格 calibration | `calibrated_nominal_grid_unavailable` | 终止；不从其它 format 外推 |
| 已授权直接坐标与校准 W/pitch/scale 联合包络不相交，或投影弱线的完整区间与对应 Grid role 包络不相交 | `calibrated_nominal_grid_conflict` | 终止并保留直接/validation 反证；不得扩大 prior、拉回 native coordinate 或静默丢线 |
| direct-rank lattice 投影后的 role 包络与退出的弱线完整区间不相交 | `direct_lattice_conflict` | 终止并保留 validation 反证；不得以 direct rank 为由静默丢线 |
| 存在 separator material 或同角色直接反证 | `direct_role_contradiction` | 终止且反证保留；不得作为噪声删除 |
| 有界重拟合不存在，或会改变 template/ordinal/relation evidence/role mapping/phase authority ceiling | `refit_unavailable | discrete_identity_changed` | 终止并报告 typed failure |
| 两个非等价 eligible candidate 均成立 | `unchanged | direct_separator_refit | projected | calibrated_nominal_grid` 各自保留 | 继续硬物理比较；不能明确分离时 `discrete_phase_ambiguous` |

Constraint rank 只由 `template_lattice_authority.py` 计算。相同 `evidence_group_id` 的多个坐标只贡献一行；
若同组绑定多个 role，按最低 role index 选择该组的 canonical rank row，其余 native coordinates 仍完整保留，
不能因 rank 去重而合并坐标或隐藏 runner。候选投影按本次待拟合的 adjacency relations 计算 rank，不能
沿用变更前 nominal 方程的 rank；全部 advance 由实测 gap 表达时，pitch 可从直接方程中消去，降秩后
必须走已有校准 Grid 路径或报告其不可用，不得冒充直接满秩重拟合。Measured separator endpoint 不进入
global rank；其 immutable evidence identity 只包含 relation family、ordinal、直接 observation ID 与
signed-gap interval，不包含随共享
W/pitch 重算的 derived delta/kind。整个 projection 只消费已登记 evidence，候选数、角色数与重拟合次数均受
原 template 上界约束，不增加 TIFF 读取或第二 detector。当前完整路径最多 6 次 fit pass，覆盖 provisional、
source pitch、base relation、direct separator refit、双候选 local completion 与 selected source-W refinement；超界产生
`producer_bound_exceeded`，不能截断或静默跳过。

| 直接约束状态 | 连续参数结果 | 离散选择结果 |
|---|---|---|
| rank < 3 | `template_interval_center` 或 `direct_width_at_fixed_pitch` 仅提供搜索代表 | 继续独立核验 Grid 及缺失角色权限 |
| rank = 3，最小二乘位于全部硬区间内 | `direct_least_squares` | 继续按既有物理支持比较 placement |
| rank = 3，无约束解越界但联合可行集非空 | `bounded_direct_least_squares` | 继续保留所有合法 runner |
| 受约束后两个离散 fit 均合法且不能等价合并 | 两者各保留自己的参数与证据 | `discrete_phase_ambiguous`，不得强选 |
- Source pitch 必须由至少两个不同直接 separator 位置建立候选无关的材料 lattice。一个 separator
  只能证明自己所在 adjacency。同角色 advance 的照片序号来自当前候选，只能在该 placement 内
  收紧相关 pitch；raw `RESOLVED`、相容区间形成多数交集或较高 coverage 都不能将它升级为
  整条 lane 的硬模板。没有独立材料 lattice 时保留原编译模板，不用某一候选的序号排除其它解释。
- 三格的两处分隔带产生 phase 假设后，可将独立外侧材料对的内边与另一端实测边放入同一份短条段候选。
  两处分隔带各须覆盖三区域，端点须是跨条片的原生测量，外侧材料对与内部分隔带无共用支撑。
  全部三张的原生宽度域须有共同可行值，首边与原 phase 假设相交，同侧端点的实测 advance 落在编译 pitch 域内。
  普通搜索已找到同一完整六边映射时直接复用。其余满足上述条件的映射可用两端和靠端分隔边各一次初始化，
  继续全部普通竞争、原角色复核与安全 Gate。正向与反向均按物理顺序核对。同一 phase pass 至多扫描两个外侧角色，
  新 seed 和其完整六边键使用原 `H×max(6,R)`、临时存储和拟合上限，不增加 pass 或重读 TIFF。
  普通报告保留两处材料假设的原始 band／endpoint 账本并重放编译；开发报告还从原输入重放全部竞争。
- 两处分隔带的四条边各有原跨条片直线域，且原完整区间各自证明正间距时，可与一条同样独立获权的
  原生首边或末边提出五边初始化。中间格和已有外端的完整原生宽度域须有共同值，另一端仍由原测量
  和资格流程判断。首末端各自只有一个独立实测边，而且三个完整原生宽度域具有共同值时，还提交一份
  同时要求全部六条边的联合种子。每条原 edge 至多测试两个外端角色，六边联合至多一份。新增种子进入
  既有 span 拟合批次，原普通种子与单端解释继续参与竞争。拟合后由原边和分隔材料核验各处实际间距，未定的末端继续接受
  独立保护和预算检查。Span 额外存活量按 `1024+128D+640S` bytes 计入原 phase 峰值，S 为实际 span
  种子数，所有拟合和场景复核共用原上限。
- Source pitch 的物理区间由原边 `effective_full_position_interval_px` 传播：材料 band 中心使用两侧
  完整区间；placement 的同角色 advance 使用两端完整 anchor 区间及自身完整 adjacency prefix。
  统计 fit 区间和 native canonical coordinate 继续用于匹配与代表，不能替代完整物理范围
  成为 Grid 或联合可行集合的硬边界。两点 phase 闭合、ordinal、原生联合约束、反证与预算检查保持独立。
- 两个 separator 可以提出 pitch，但不能用同一对事实自证照片 ordinal 或 absolute phase。短片条先在
  该 pitch 编译的模板内执行既有两点 phase hypothesis 检查；只有该区间内的完整合法 fit 还绑定了
  不属于这两个 separator 的独立 direct support，才提交该 pitch 与 phase authority。这次既有检查必须
  消费原登记 measurement sets 与校准 Grid prior，先完成同一 candidate authority projection；仅 raw
  `RESOLVED` 不构成权限。独立 support 必须是投影后仍保留的 `PHASE_ANCHOR`，其原
  `DirectRoleAuthorityFact` 为 `supported`，且 evidence group 不属于这两个 band。退出的弱线、
  local refinement 或失败 projection 不能闭合该假说。独立闭合失败时，
  `TemplatePitchCalibration.pitch_hypothesis_withheld` 保留原材料 identity 和 hypothesis，pitch observation
  authority 为空。既有后续 pass 使用原编译模板，不再消费该 hypothesis。除下述独立序号证明外保持 Review。已有
  phase failure 不被覆盖；原本 resolved 的结果记为 `adjacency_topology_unresolved`。Producer bound 不能
  被当作闭合失败再退回搜索；provisional、两点检查或 base fit 的 bound 直接进入终态竞争结果，
  原失败与工作量只传播一次。fit pass、hypothesis、role 与查询上限不增加。长片条中的两点还可能跨过一个或多个已测 local advance，
  只能缩小 pitch 搜索。至少三个独立 material 位置形成周期闭环后，separator lattice 才能自行收紧
  absolute phase；不同解释仍保留为离散 placement。
- 若两点检查已有完整投影但仍有竞争，`template_partition_order.py` 可在原宽模板独立解出唯一物理解后
  复核序号。最终竞争仅一份通过原始及投影资格的成员，前后绑定完全相同。相邻两处正间距的登记边对、
  片基分区实测墙和两点检查的原 band 必须分别一致。首端或末端须有独立的原生画面证据，对应的绝对
  相位锚点经过投影仍获权且不依赖两道分隔或共同宽度。逐项核对两点竞争全账本，仅原 Grid 物理矛盾
  或在全部三区均被原图画面反证的同一端点绑定可排除。其余成员须保留同一个独立锚点和周期序号，
  所有保留的角色均匹配原宽模板，至少一项匹配全部绑定。原宽模板的代表相位、步距和宽度还须分别落在
  各成员已登记范围内。此比较只核对顺序，原两点假设继续不获权，不改变任何物理域。每个早期成员至多
  复核两端各一次，按原序号角色核验上限逐项预留。图像归属、完整输出范围与余量继续在最终几何上独立核验。
- 开发报告的逐锚稳定性检查每次从原账本移除一个独立证据组。重新拟合只保留同次仍存在的分隔中心，
  至少三个中心且仍含原生间距实测时才可继续使用该组中心。
- 未标 ordinal 的 separator lattice 只枚举 `直接 band 对 × 有限 ordinal distance`，并在循环前
  检查编译上界；超界直接产生 `producer_bound_exceeded`。合并数值相容的间距和相位状态时保留全部原
  band 到间隔序号的对应。只有每个序号和每个独立原 band 都唯一对应时，数值组才可授予材料 lattice
  权限。同一片间位置的多次测量继续参加原边界竞争，独立位置只计各自已证明的序号。
- 同一 template、integer offset 与 local topology 下，若两个 fit 只分别携带互补的 START/END
  observation，所有 phase、pitch 与 role interval 都相交，且同一 role 没有绑定不同物理 support，
  它们是一个连续 placement 的联合证据，不是 runner。合并只取联合可行区间与 observation 并集；
  ordinal、support identity 或 local relation 不同仍是离散竞争。
- 离散 placement 与 local topology 必须先在没有 source W evidence 的候选空间中完成有界竞争。普通 local
  refinement 必须使用 format 编译的完整物理 W interval，不能用正在受检验的 fitted Grid W 过滤自己的
  反证；source-wide 与跨高度联合 edge 优先尝试唯一闭合，不能唯一时仍保留全部注册观察参与冲突判断。
  宽度相容性使用两端 native full interval 的有向差与完整物理 W 相交；代表宽度越界不能单独排除
  完整区间仍可能成立的边对。单边或双边补全只接受完整可能集合中的唯一解；多份区间相容时继续
  保留未决，不按代表点择优。原 native canonical、完整区间、角色资格与 global phase／pitch 不改写，
  W 交集只用于资格判断，不裁小原始测量或自行增加 rank。
  共同 W 的校准先验从模板生成时即生效；可靠配对形成后，不论 retained proposal 是否已取得 placement
  资格，唯一 `SourceFrameWidthAuthority` 都可以从局部直接事实测量该 source 的 W。恢复 pre-local
  proposal 后，先按恢复的 native binding 重评直接角色、lattice 与 coverage，再测量 W；不能用恢复前
  空 fit 的权限摘要跳过已存在的直接事实。原 phase failure、runner 与资格阻断继续保留。测量、消费与自动输出
  是三个职责：远处 coverage、全局 phase/rank 或另一角色的反证不得抹去已可靠测得的局部宽度。其
  基础闭合包括：至少两张具有独立直接双边的完整 Frame 形成 `independent_complete_frames`；或全部保留的
  direct-role 坐标系统已使 `(phase,W,pitch)` 达到 rank 3 时，把同一线性系统对 W 的有界投影记录为
  `direct_lattice_closure`。后者只是一份相关 W，不是第四条证据，不回写
  `GlobalLatticeAuthority.frame_width_observation_ids`，也不增加 constraint rank。每条 direct constraint 保存
  native coordinate interval；若其前缀已有 measured gap，先扣除同一直接 signed-gap interval，再投影 W。
  Contact/Overlap 不进入这条普通 source-W 闭合路径。

  用户只请求一格时，唯一 Frame 的两条 native 长边若都已有 topology-independent 坐标权限、不同
  observation／evidence-group 身份、完整正宽度与物理范围相交，则该完整 pair 已覆盖全部请求 Frame，
  以 `complete_single_frame` 测量同一 placement 的 W。它不要求不存在的第二格，也不把未使用的 pitch
  冒充已测量；多格只有一个完整 pair 时继续沿用原最低条件。原配对角色、完整误差、scope、全部
  W-owning role 与 phase-anchor identity 均须保留，不能由单边、partial-height 或模型推断组成该证明。
  该 basis 不登记新的 width rank，不改变 phase、runner、ordinal 或角色；唯一格两端已由 native 拥有，
  因而不能用它授权任何 missing-role 宽度推导。W→H 仍是 rank 0 的相关推导，必须显式保存并核对原
  `width_authority_basis`；只有该完整单格 basis 可以使用恰好两条原 W observation，不能据此降低普通
  source-W provenance 条件。原 Cross、holder、完整竞争集合与输出 Gate 继续独立核验。

  原完整 Frame 与 direct-lattice 基础均不能闭合时，两张相邻完整 Frame 可以用
  `connected_complete_frames` 保存一份相关 W。四条 native 边须先各自拥有 topology-independent
  坐标权限，原始 transition 集合非空且两两不重叠；中间两边精确对应同一已登记正宽 separator 的
  END／START，三个 evidence group 的身份必须完整保留。该 band 可以是 normal、narrow 或 wide，
  仍由原 material 资格拥有，不能把二区域支撑写成三区域。共享 band 始终是一份相关事实，不能计成
  两张独立 Frame。全部合格完整 Frame 的完整宽度取 hull，不取交集、平均或有利子集；Overlap
  涉及的 Frame 不参加。证明保存原完整角色账本、native 边、实测 band、连续邻接前缀及原 source
  轴状态，并重放全部配对和连接。它只测量同一 conditional role mapping 下的 W，不补 phase、ordinal
  或 rank，不授权额外 native rebind 或弱线让位。唯一追加用途是第 6.4 节规定的其它 Frame 单侧
  保守测量域；其它仍要求独立完整 Frame 的消费路径保持原限制。

  各基础都先保存不依赖 fitted Grid W 的测量区间，再由消费端与 retained placement 的连续 W 相交；
  交集为空时保留测量和完整 proposal，以 `source_frame_width_conflict` 阻止该 placement 获得资格。测量的
  canonical W 只是区间内代表值，不是额外的精确约束；原联合拟合代表仍在交集内时保持它，不能单独换成
  测量中心而破坏 phase/pitch/W 的相关性。消费端保留原测量与完整交集；W 区间或派生关系变化时，即使
  canonical W 未变，也须同步更新同一 Grid 的派生 gap、local delta 与缺失 role 的 model/full 区间。
  只有完整 consumed pitch-fit 与 adjacency state 均未变时，才直接保留已有联合投影区间。Native binding
  的 identity 与原生 fit/full 坐标不变，联合可行状态仍须由下游完整检查。
  Catalog separator 是搜索先验，消费后的普通 gap 由同一 W/pitch 差值导出；直接 signed gap 保持 native。
  最终阶段重新评估 opposite
  inference 与 Gate；不得重编译 template、搜索 phase、删除 runner、改变 ordinal 或参与先前的离散选择。
  `placement_scope` 明确区分 `resolved_placement | retained_ambiguous_proposal | retained_unresolved_proposal`。
  后两者只改善保留的 pre-Gate proposal，原状态、typed failure 与 runner 原样保留，不能因此取得 candidate
  或 auto 权限；只有
  resolved placement 才运行额外 native pair/单边 local rebind。Authority identity 固定绑定 scope、template、
  integer offset、全部 phase-anchor role 与实际拥有 W 的 role；无关晚期 refinement 可以变化，W-owning role
  或 phase anchor 变化则 authority 失效。完整 Frame basis 中所有物理相容 Frame 以完整
  uncertainty 进入一个保守 hull；direct-lattice basis 保留全部 retained direct constraint IDs 与 observation，
  不能挑一组三行形成更有利的 W。每条参与测量的 fact 必须与 binding 的 observation/evidence-group identity
  完全一致；重复 ledger identity 无效。Partial-height-only、outer-material-only、Contact/Overlap 关联 Frame
  或不相容的残缺可见长度不能成为完整 W 观测。
  恰好三条约束时，W 是该满秩系统的精确区间投影；过定系统则只使用全部 direct coordinate 做一次
  direct-only 最小二乘，并让每条 coordinate interval 与其实际 fit residual 通过同一个线性 estimator
  传播到 W。真实 source 允许小幅 Frame-width 变化，因此过定系统不要求零 residual；但 calibrated prior
  不参与求出 direct W，任何 retained line 也不能被静默丢弃。恰好三条独立约束的完整区间投影与
  source physical W 分布不相交时产生 `physical_width_conflict`；其区间中点在分布外不构成整组反证。
  测量保留原完整区间，轴状态按既有 owner 取完整交集；仍须通过下游相关状态、原生边、拓扑和预算
  检查。过定系统另传播了拟合 residual，继续保留原 direct estimator 位于 source physical W 分布内的
  条件，不能用 residual 扩张代替该条件。冲突不能回退到完整 Frame basis。
  当同一 retained placement hypothesis 同时拥有这两组合法 W 约束时，canonical owner 必须取二者交集并发布
  `reconciled_direct_constraints`；observation identity 与 constraint ID 都完整保留，但不把同一 direct system
  再登记为新的 Frame-width rank。交集为空产生 `physical_width_conflict`，不得选择有利的一组。
  `template_width_components.py` 保存交集前的完整原生 Frame W 分量：原 source 轴状态、全部已准入完整
  pair 的角色事实及原生 full 坐标逐项保留，按原物理区间裁剪各 pair 后取完整 hull。该分量只说明测量
  来源，不是第二个 W authority，不替换 canonical 交集，也不能绕过任一冲突或 placement scope。
  已由观察收紧的输入轴状态，或曾借 W 排除同角色材料竞争的 donor，都不能标为宽度独立；
  `DirectRoleAuthorityFact` 明确保存这类排除的 conflict ID 和所用 W 区间，原角色权限不因记录而扩大。
  Direct-lattice W 同时保存每条 retained coordinate row 扣除过的 measured-gap 前缀及其 band、END、
  START 原身份和完整 gap。原 observation ID 名单未列出某条边，不代表 W 与它独立；弱线让位必须一并
  检查这些间接父项，且不能使用借 W 筛选过角色准入的 lattice 自证该角色。关系父项改变时 authority
  不再匹配原 placement。新增快照的常驻量和访问上限由 `evidence_retained_byte_bound`／
  `evidence_value_visit_bound` 统一计入生产与历史成员的原预算；receipt 历史字段 `source_width_chain_*`
  表示全部 source-W 证据费用。额度不足产生 `native_component_work_bound_exceeded`，不扩大上限。
  同一相关 W 可以推导多张单边 Frame 的 opposite；双侧都不可见的其它 Frame 仍由同一 Grid 的
  W/pitch、absolute anchor 与局部关系放置，不得阻止单边推导，也不登记成 W observation。这些推导不增加
  独立证据。若 direct-lattice W 的建立伴随某条 registered local boundary 被投影退出，该线是直接反证，
  不能再用同一 W 授权缺失角色；产生 `direct_lattice_counterevidence`。一个仅由两高度局部 support 形成、
  没有直接坐标权限的 `LOCAL_REFINEMENT`，只有在 W 不依赖该线、opposite 已授权且 W 走廊内唯一相容时，
  才可让位于 `opposite + correlated W`；原 observation 只保留为 validation provenance，不能收窄 W 或增加
  rank。已经由 measured Separator/Contact/Overlap 拥有的 endpoint 不得在此退出；其它完整未观察 Frame
  的存在也不得阻止这条局部单边推导。让位时，原弱线的 model/full 坐标 hull 必须同时退出联合约束，
  仅将该角色恢复为当前 Grid 的完整边际区间；其它已投影角色区间保持不变，避免弱线继续压窄远处未观察 Frame。
  若某张 Frame 原本双侧都未绑定，但完整 format W 走廊内已有多组 registered native edge，而独立 source W
  能唯一留下其中一组，则允许在固定 placement 上追加一次有界 local lookup 并绑定该原生 pair。它不读取
  新像素、不生成坐标、不改变 phase/pitch/ordinal，也不能在多解时强选。若双侧未绑定 Frame 只有一侧存在
  唯一 intrinsic-authorized native edge，且另一侧完整 registered corridor 没有任何候选，同一份独立
  source W 也可以先保留该 native coordinate，再以完整相关 W 推导 opposite；另一侧存在任何观察、同侧
  intrinsic 多解或 source W 不可用时均不得使用。该合同同样适用于 calibrated Grid 生成的 selected fit，
  但 format/Grid W 自身没有这项权限。最终直接角色权限、outer authority、adjacency coverage、
  counterevidence 与固定框包含检查仍须重新完整评估。

| source W 与缺失角色状态 | 结果 |
|---|---|
| 没有 retained role mapping | `placement_hypothesis_unavailable`；不能虚构完整 Frame 配对 |
| count 为 1，唯一 Frame 两端均为已有独立合格 native 坐标，完整 pair 覆盖全部请求 | 建立 `complete_single_frame` source W；保留原 scope／phase 缺口，不加 rank，也不推导缺角色 |
| 至少两张正确配对、独立且完整的 native Frame；全局 rank 不足、远处 coverage 不完整或 placement 尚 unresolved | 建立 `independent_complete_frames` source W；保留原 placement 缺口，不能以 W 冒充 phase/pitch/coverage |
| 两张相邻完整 native Frame 由同一实测正宽 separator 连接；四条已有获权边、三个原 evidence group 和全部 raw 身份均闭合 | 原闭合基础不可用时建立 `connected_complete_frames`；保存相关完整宽度 hull，不增加独立票数、rank、phase 或 native rebind 权限 |
| 某个配对角色不具权限或有反证 | 该 pair 不参加 W 测量；其它合格完整 Frame 不受牵连，原角色反证继续保留 |
| 全部 retained direct-role constraints 共同达到 rank 3，且参与约束本身有效 | 建立 `direct_lattice_closure` source W；全部约束参与同一相关 W 投影，不挑有利三行，也不再登记 Frame-width rank |
| 上述两组 W 约束同时可用且区间相交 | 建立 `reconciled_direct_constraints`，只发布交集；保留完整 Frame ordinal、rank-3 constraint 与 observation provenance，不增加 rank |
| 上述两组 W 约束同时可用但区间不相交 | `physical_width_conflict` → `source_frame_width_conflict`；不得挑选任一组 |
| Rank-3 direct system 与 source 物理 W 区间不相交 | `physical_width_conflict` → `source_frame_width_conflict`；直接反证优先 |
| retained ambiguous/unresolved proposal 且 W 已测得 | 只修正该 proposal；保持原状态、runner 与 phase failure，不运行额外 local rebind，不取得 candidate/auto 权限 |
| source W 测量与当前 placement W 无交集 | 测量仍 `supported`；消费为 `source_width_placement_conflict`，完整 proposal 与测量均保留 |
| 没有缺失角色 | 不需要 W 推断，全部直接 native coordinate 保持不变 |
| 任一 source-W basis 已闭合，目标 Frame 有一侧直接边缘 | `supported`；只对该类 missing role 推导 opposite，不增加 rank |
| `direct_lattice_closure` 已闭合，但先前投影退出的 registered local boundary 仍构成 counterevidence | `direct_lattice_counterevidence` → `frame_width_inference_unavailable`；不能用相关 W 删除反证后自证缺失角色 |
| 至少两张其它完整直接 Frame 闭合共同 W；某个双侧未绑定 Frame 在该 W 内只有一组 registered、intrinsic-authorized native edge pair | 固定 placement 上绑定该 pair；随后重新计算直接权限、outer、coverage 与 Gate |
| 至少两张其它完整直接 Frame 闭合共同 W；某个双侧未绑定 Frame 只有一侧唯一 intrinsic edge，另一侧 registered corridor 为空 | 保留该 native edge，以同一相关 W 推导 opposite；calibrated Grid 不能把自己的 W 冒充这份 authority |
| 双侧未绑定 Frame 没有上述唯一 pair 或唯一单侧 edge | 保留已有 Grid proposal；其放置和准入由 anchor、pitch、local relation、coverage 与完整风险包络负责 |
| 无权 `LOCAL_REFINEMENT`，opposite 已授权，W 不依赖该线，且 W 走廊中只有该线相容 | 该角色成为 `validation_only`；完整相关 W 推导坐标，记录 role index 与 validation observation ID |
| 弱线参与 W、opposite 未授权、W 走廊多解，或该线承担 `PHASE_ANCHOR` | 不让位；原 `direct_role_binding_authority_unavailable` 保持 |
| 全部 source-W 基础均不能闭合 | `source_width_closure_unavailable`；缺失 opposite 时继续为 `common_width_authority_unavailable` |

`SourceFrameWidthAuthority` 只回答 W 是否已独立闭合；它不自动证明由 W 推导的 opposite 与相邻 Frame
仍保持普通 topology。`SourceFrameWidthTopologyAssessment` 在 correlated-W inference 已实际取得角色权限后，
对两侧都由 native boundary 或 native + W 拥有的 normal adjacency，检查当前 placement 消费的完整 W
交集，而不是重新引入已被合法约束排除的测量状态。若邻接侧属于完整未观察 Frame，该关系仍由既有 Grid
authority、coverage、counterevidence 和联合可行集合拥有；不得把相关 Grid/W 的两个边际区间当成独立反证。
Grid 中两个 model role expression 的普通 `P−W` 正 gap 也不能替代实际 native 边与另一 Frame 的
Grid 边之间的联合关联证明；未被原联合约束拥有的 native departure 仍须独立闭合，不能只传播 model 标签。
未执行或
unavailable 的 W inference 不转移坐标所有权，因此 assessment 为 `supported` 且 facts 为空，原 typed
failure 保持；direct measured separator、Contact 与 Overlap 已有自己的关系 owner，不由本检查重新解释。

| correlated-W 对普通 adjacency 的最终影响 | 结果 |
|---|---|
| 完整 signed-gap interval 的下界 `>= 0` | `supported`；W inference 可以继续进入后续 authority、Gate 与预算 |
| signed-gap interval 同时包含负值与非负值 | `normal_adjacency_unresolved` → `adjacency_topology_unresolved` |
| signed-gap interval 全部 `< 0`，但没有已证明的 `OverlapRelation` | `normal_adjacency_contradicted` → `adjacency_topology_unresolved` |
| W inference 未获权限，或最终没有由 W 推导的 opposite 角色 | `supported`、空 facts；不得抢占消费冲突、counterevidence 或其它先发生的 root |
| 邻接侧来自完整未观察 Frame | 不登记独立 W topology fact；保留 Grid 的联合关系与全部后续检查，空 facts 不代表该关系已通过 |

该 assessment 不选择有利 W 子区间、不创造 Contact/Overlap、不新增 evidence、rank、query、candidate 或
score；它只遍历至多 `count - 1` 个关系，工作量为 `O(count)`。同一 W authority identity、每个受影响
relation ordinal、实际 inferred role、完整 signed-gap interval、canonical gap、state 与 typed failure
进入 current report 和 Debug。

Source H 的直接 authority 仍只来自 selected、唯一且直接的 aperture top/bottom pair；enclosing support
或单侧 fixed-H 推断不能冒充 direct H。Source W 只能经第 2.1 节校准比例区间产生一份相关 H 推断；它
不增加独立 rank，且 direct H 始终优先。

被模板选中的 edge 仍须取得 `DirectRoleBindingAuthority`，才能让自己的 native coordinate 进入最终
placement；“观察到了”本身不等于“有权决定裁切”。权限只来自以下独立物理闭环：

| edge 空间支持与关系 | 角色坐标权限 |
|---|---|
| 同一 edge 直接覆盖三个独立高度区域，且所选角色属于原像素资格或唯一 source-wide material 角色 | `source_wide_edge`，允许 |
| 一条局部 direct edge 唯一绑定三区域局部弱信号 aggregate，且所选角色已独立合格 | `aggregate_union`，允许；两者仍是一份相关证据；宽缓 material aggregate 单边不取得该权限 |
| 已登记 Contact 的同一 physical edge 精确共享相邻 END/START、evidence group 与 native coordinate | 共享两侧可使用该 edge 原有的 `source_wide_edge` 或 `aggregate_union`；单侧 raw role hint 不撤销共享资格，弱 edge 不取得新 basis |
| 同一三区域联合 separator 的 material 与两侧 END/START edge 都覆盖三个独立高度区域 | `separator_pair`，两侧均允许；缺一项则只保留诊断事实 |
| 同一 source-wide separator 的两侧 edge 原子绑定到一个 adjacency | `separator_pair`，两侧均允许 |
| normal separator 在两个独立高度区域成立，且两侧原子绑定到同一 adjacency，其中一侧已由上述任一完整闭环授权 | 只向另一侧传递一次 `partial_height_separator_pair`；该 placement 还必须取得下述两侧 aperture-domain authority |
| 两高度 separator 的两侧都只有局部 edge | 不能互相授权；`direct_role_binding_authority_unavailable` |
| 两条局部 edge 的间距只与 catalog 或 source W 相容 | 只能证明尺寸未冲突，不能让两条无 intrinsic/pair 权限的线互相授予 native coordinate |
| source W 在固定 placement 中唯一选择一组各自具有 intrinsic 权限的 registered pair | source W 只消除本地多解；两条 native coordinate 的权限仍来自各自 source-wide/aggregate basis |
| 双侧未绑定 Frame 只有一侧唯一 intrinsic edge，另一侧完整 corridor 无候选，且 source W 已独立闭合 | 该 edge 保留自己的 native coordinate；opposite 只来自相关 W，不冒充 direct observation |
| 无权局部 refinement 满足上方独立 W 让位合同 | 弱线不取得 native coordinate；由已授权 opposite 与完整相关 W 推导该角色 |
| 只覆盖局部高度，且没有上述任一直接闭环 | `direct_role_binding_authority_unavailable` |

`photo_geometry/template_separator_support.py` 是 separator connected component、相关证据 identity 与
material role authority 的唯一 owner。它先把共享任一 physical edge 的全部合格 normal band 合并为一个
`SeparatorSupportComponent`；整个 component 始终只有一个 `evidence_group_id`，不能把同一材料结构重复
计入 rank。角色权限按下表一次决定，phase、direct-role ledger、stability、alignment、Report 与 Debug 只
消费同一份 resolution：

| component 中的 source-wide pair 与 edge 关系 | `SeparatorRoleAuthority` |
|---|---|
| 没有覆盖全部三个独立高度区域的 pair | `unavailable / insufficient_spatial_support`；partial-height band 只可按既有合同从独立授权的 opposite 传递一次相关权限 |
| 恰有一个 source-wide pair，且 endpoint 没有形成角色相反的拓扑分叉 | `supported`；该有序 pair 原子授予 `END → material → START`，其它 partial-height alternative 不投票 |
| 同一 component 存在多个不同 source-wide pair | `contradicted / alternative_pair_interpretations`；不得挑选其中一组 |
| 唯一 source-wide pair 的 endpoint 同时参加另一 pair，且其独立 role hint 与 material role 相反 | `contradicted / endpoint_role_conflict`；不得让同一 physical edge 同时承担相反 separator role |

孤立 endpoint 的单条方向 hint 弱于唯一 source-wide material pair，不能单独推翻它；只有另一 pair 形成的
真实 fork 才构成上述冲突。Material pair 也不能抹去 endpoint 已有的像素角色候选：窄材料带可能处于
aperture 边缘内部。Phase 保留原角色与 material 所授角色的并集，再由既有全局约束与候选竞争判断；
两种解释仍是同一 observation/component，不能重复计为独立票数或 rank，也不借此增加坐标权限。原角色不能借 material
的相反角色权限获得 native coordinate；最终仍须通过自身的 direct-role ledger。
即使唯一三区域 pair 的完整原生区间严格位于某个 Frame 的所有可能边界以内，两端均未绑定时，
也不能只据几何内含把它升级为该照片必须遵守的间隔或拓扑反证。正向 pair 角色权限不建立照片序号；
关联反证仍须满足第 7.1 节的候选自身绑定、伙伴、完整走廊和原生物理条件。
所有 partial-height band 仍留在同一个 component 中供 provenance、反证与一次
相关权限传递使用，但不能创造第二份 phase/rank authority。该 owner 不读取新像素、不选择 ordinal、
placement 或 winner，也不按强度分数消解多解。

Component 的正权限取消不删除完整材料反证：在 `contradicted` component 中，每个三区域 normal pair
仍分别登记 END 端被选作 START、START 端被选作 END 时的原 band ID。该 selected role 的 intrinsic basis
可以保留，但 fact 进入 `contradicted`；不绑定缺失伙伴、不推定伙伴 ordinal，也不套同角色替代坐标的 W
过滤。角色一致、无关联 edge、只有两区域材料或独立无冲突 component 不走这条反证路径；Contact/Overlap
关系本身不生成材料反证，也不能删除同一 endpoint 已登记的完整材料反解。

独立 source W 用单侧原边补齐两边均未绑定的照片时，先按原完整候选集合核验本侧唯一、对侧无登记，
再由 `contradicted_component_roles` 复用上述三区域材料反证。若唯一单边恰是被否定的方向，保留空位，
不将其补为直接坐标。反证索引每个合格材料对至多两项，沿用局部角色遍历和内存上界。不得通过过滤
候选制造唯一性，已绑定的边、完整边对、同角色竞争、Grid 推导和后续 Gate 均保留原有核验。

局部角色补齐只消费上述唯一获权 pair，并继续检查 ordinal、完整 W 区间和既有 binding；正常材料资格已
检查 gap 上界，不再把 nominal gap 下界作为原子闭合的附加许可。真实窄 separator 保留自己的实测间距，
不能用标称间隔覆盖 native endpoint，也不能以此绕过竞争或 partial-height 权限条件。
原子配对先在两端完整候选角色域中施加相邻 `END → START` 约束，再判断该 pair 的联合 ordinal
是否唯一；不要求组合前两个单端域分别唯一。单边独立补齐仍使用原单端唯一条件。原像素角色全部
保留，材料角色不删除相反像素解释；其它 phase、Contact、Overlap 和所有原观察继续接受原完整检查。
同一 pair 可落入多个 adjacency 时拒绝；完整 component owner 先核验互斥端点集合、唯一 source-wide
pair 和全部角色分叉，再接纳该 exact pair。同一 adjacency 存在不同物理 pair 时，也不得取先到的成功前缀。
已有绑定只可沿用原 role，精确退出项不能经材料关系恢复；每个唯一 pair 仍须通过原完整物理 W 检查。
完整角色域在原 `H×R` fact／role 扫描内使用有界 R 位整数保存，联合约束不枚举角色笛卡尔积；
候选 mask 共用原 `64HR` metadata 预留，不重复建立 component 已拥有的端点冲突表，不增加查找、像素、拟合或锚点上限。

Separator pair 的 identity 必须保留物理方向，canonical 顺序始终是
`前一 Frame END → material → 后一 Frame START`。同一两条 edge 的反序 tuple 不是等价集合：若 selected-only
local refinement 较晚补出精确反序绑定，该 candidate 产生 `direct_role_contradiction` 并被淘汰。只有已经在
同一 bounded competition 中保留、且自身权限已完整评估的 runner 可以晋升；淘汰 candidate 的精确
`(role_index, observation_id)` 不得在 runner 上重新绑定，但 observation 仍完整保留为 counterevidence。
整个 late elimination 最多评估两个 selected fit，不生成候选、不读取 TIFF，也不按分数复活 runner。
仍获权限的 `LOCAL_REFINEMENT` 属于原离散 identity，不能因它不增加 global rank 被误报为
`discrete_identity_changed`。

短 edge 仍保留为 observation；失败只撤销它的坐标决定权，不删除像素事实。全局 rank 计算必须排除无权
角色，不能先让短线闭合 lattice，再由该 lattice、catalog W 或同一 Frame 的另一条短线反向证明短线。
两高度 separator 的 donor 必须在所选角色上独立获权，不能只按 edge identity 借用相反角色的
intrinsic basis。接收 edge 可以覆盖两个或三个区域；若其目标角色仍只由两高度材料传递，basis 仍为
`partial_height_separator_pair`，不能因线本身覆盖三区域而改成 `source_wide_edge`。
两高度 separator 的权限传递只执行一遍，`partial_height_separator_pair` 不能继续为相邻关系播种，也不能
把同一关系计成另一份独立 rank。它只允许 phase/lattice 暂时保留该 native coordinate；最终 selection 还须
由 `template_direct_role_aperture_domain.py` 对每条这类 edge 建立独立
`DirectRoleApertureDomainAuthority`：

1. 短轴必须是唯一两侧 direct `APERTURE_PAIR`，或唯一两侧 `ENCLOSING_SUPPORT_PAIR` 经校准 fixed H
   闭合出的 aperture；单侧 W→H 推断不能建立该域；
2. 使用 cross 的完整 top/bottom 位置区间、共享方向区间和该 edge 的完整长轴位置区间，投影出所有可行
   状态共同拥有的保守 aperture 内域；
3. 该 edge 全部已登记 trace 的 pixel-center span（含两端各 `0.5 px`）必须完整位于该内域；不能只检查
   canonical line、挑选有利方向或扩大 aperture prior；
4. 该证明只消费 selected、registered evidence，不读取像素、不生成候选、不改变 rank、phase、W、pitch
   或 native coordinate。

| partial-height separator 权限 | 两侧 cross 域 | 全部 trace span | 结果 |
|---|---|---|---|
| supported | direct aperture pair | 域内 | `supported`；native role 进入后续 content/Gate/预算 |
| supported | enclosing support 闭合的唯一 fixed-H aperture | 域内 | `supported`；enclosing support 不冒充 direct H |
| supported | 单侧、无共享方向或无唯一两侧域 | 任意 | `direct_role_aperture_domain_unavailable` |
| supported | 两侧域在完整不确定性下坍缩 | 任意 | `direct_role_aperture_domain_conflict` |
| supported | 任一登记 trace 越过保守内域 | 域外 | `direct_role_aperture_domain_conflict` |

这样可以吸收发布版“局部 separator edge 与整体 outer/cross 共同工作”的有效能力，同时仍禁止把两个不完整
机制叠加成批准。独立闭合的 source W 不得覆盖真正有权限的 native coordinate；上表的 validation-only 局部线
不是 competing placement，也不能反向收窄 W。若同角色 separator-material alternative 与 opposite role
形成的全部可能 W
都和这份独立 source W 不相交，它不再是合法 runner；正在拟合的 Grid W、catalog 中心或未授权局部线都
不能做同样过滤。其它局部观察与相关 W 不唯一相容时保持 unresolved。每个 bounded phase
candidate 与最终 selected fit 的直接坐标权限都由 `template_direct_role_authority.py` 唯一拥有；让位与
source W 校准/相关推断由 `template_frame_width.py` 拥有，固定 placement 上的本地 rebind 由
`template_phase_refinement.py` 调度、`template_phase_observations.py` 执行，
短轴域由 `template_direct_role_aperture_domain.py` 唯一证明，`template_selection.py` 只消费其终态；这些
owner 都不读取新像素，也不按强度选择 winner。

在完全由 direct evidence 闭合的 rank-3 路径中，未观察 separator 的正常 adjacency 只有同时满足以下
条件时，才可使用 `local_delta = 0` 并由已确定 Grid 补齐 START/END。下列首尾直接角色要求只属于这条
direct-only 路径；第 7.2 节的校准 Grid 路径以绝对 anchor 和联合校准包络取代它，不把首尾 Frame 直接
角色误当成通用要求：

1. 全部已选直接角色的 `DirectRoleBindingAuthority` 为 `supported`；
2. `GlobalLatticeAuthority` 已用独立直接证据达到 rank 3；Grid 没有参与创造 phase 或 ordinal mapping；
3. 该 adjacency 的 END/START 完整传播区间形成 `required_interval`，每条预登记 sequence trace 上都由
   已完整执行的 `SEQUENCE_ANCHOR_WINDOW` ownership interval 覆盖全部整数像素中心；
4. 同一 adjacency 没有直接 wide/narrow gap、contact、overlap、角色冲突或其它 typed 反证；
5. 一旦使用正常 Grid 推断，首张与末张输出 Frame 各至少有一条直接绑定的长轴角色。内部 adjacency
   coverage 不能证明 source 外侧的一整张 Frame 存在，Grid 不得从片夹或 holder fill 凭空创造它。

| 直接角色权限 | 全局 rank | adjacency coverage | 外侧 Frame 直接角色 | 直接局部反证 | 结果 |
|---|---:|---|---|---|---|
| supported | 3 | complete | 首尾各至少一条 | 无 | 允许既定 Grid 使用 `local_delta = 0` |
| unavailable | 任意 | 任意 | 任意 | 任意 | `direct_role_binding_authority_unavailable` |
| supported | 0–2 | complete | 任意 | 无 | `global_lattice_authority_unavailable` |
| supported | 3 | incomplete | 任意 | 无 | `adjacency_observation_coverage_incomplete` |
| supported | 3 | complete | 首或尾整张无绑定 | 无 | `outer_frame_observation_authority_unavailable` |
| supported | 3 | complete | 任意 | 有 | 直接 wide/narrow、唯一 Contact/Overlap relation 优先；冲突保持 unresolved |

`AdjacencyObservationCoverage` 逐关系保存 `relation_ordinal`、`required_interval`、参与覆盖的 query ID、
逐 trace 的离散 ownership 并集与 coordinate count，以及 `complete | incomplete`。相邻 interval 只要
覆盖相邻整数像素中心即为无缺口；任何一个可测像素中心无人拥有仍为 incomplete。全长 normalization
baseline 不产生 transition，因此不能单独充当 separator coverage；它只让全部预登记窗口复用同一批像素。
覆盖只映射既有 candidate-independent 查询，不增加 TIFF 读取；测量全局完成但某个合法走廊未覆盖时产生
`adjacency_observation_coverage_incomplete`，全局矩阵不足时产生
`global_lattice_authority_unavailable`。`OuterFrameObservationAuthority` 分别保存首尾 Frame 已绑定的直接
observation；只有两侧都非空才支持带推断的正常 Grid，否则产生
`outer_frame_observation_authority_unavailable`。这些证明都保留完整传播不确定性，并先于输出预算进入
review。

`SequenceAnchorDiscoveryDomain` 是候选无关查询走廊的唯一 owner。`coarse_strip_support.py` 先按下表决定
它可以消费的长轴搜索 interval；片夹容量与输出 count 只来自已编译的 measurement plan，不从文件名、
目录或历史 full/partial 标签推断：

| direct long hull | output count 与 lane capacity | 搜索 interval / typed authority |
|---|---|---|
| 有 | 相等 | 在完整 lane 内扩张 hull；`pixel_observed` |
| 有 | 小于 | 完整 lane；保留 hull 与 observation identity，`holder_slot_subset_conservative` |
| 无 | 任意合法关系 | 完整 lane；`holder_conservative` |

第二行只修复候选无关查询 coverage：它不居中、不选择 contiguous subset、不创建 phase/ordinal/rank，也不
把 holder extent 冒充照片边界。Normal report、development detail 与 Debug 都显示该 authority；直接 hull
继续作为诊断 observation 保存。确定搜索 interval 后，owner 从 format/count 编译的完整 `W/pitch` 区间
分别按左端锚定向右、右端锚定向左投影每个 START/END，
再加唯一的 role refinement radius、裁到 coarse support 并合并重叠 core。合并后的理论 core 是窗口种子；
相邻种子之间在中点分界，把 coarse support 内每个可测整数像素中心恰好分配给一个窗口。Measurement halo
可以重叠，transition ownership 不得重叠或留洞。右端公式直接保留同一 `W/pitch` 状态的相关性，不能先
制造 origin 区间再重复叠加 pitch 极值。全部窗口在 placement 前登记，并从同一条全长 baseline trace
切片；该分区不新增 TIFF 读取或 query，不读取 winner，也不授予 phase、ordinal 或 placement 权限。

模板放置后，`template_alignment_diagnostic` 只读比较 theoretical role 与 bound observation，并报告
直接角色权限、全局 constraint rank、逐 adjacency coverage、外侧 Frame observation authority、
`normal`、`measured_relations` 或 `unresolved`；它不搜索、不选择、不改变 placement。

当前每个 adjacency 由唯一 `AdjacencyRelation` sum type 表达；production 已启用
`SeparatorRelation`、`ContactRelation` 与 `OverlapRelation`：

- 直接、ordinal 唯一的 END → material → START 始终保存 direct gap fact；当 gap 异常或它会约束任一
  未观察 suffix role 时形成 measured separator relation。与默认值相容的关系仍以 `normal` 保存，不降格为
  未观察 Grid；全部相关 role 已直接绑定时保留 native fact，不重复增加零作用 relation；
- 该差值从下一格开始累加一次，后续仍共享同一个 source pitch；
- 多处实测变化可以同时存在，但关系总数固定为 `count - 1`，整次传播为 O(count)；
- `ContactRelation` 只能由同一条具有独立坐标权限的 physical edge 唯一绑定前一 Frame 的 END 与后一
  Frame 的 START；它保存共享 edge identity，并以 `delta = W - pitch` 进入同一次 prefix 传播；
- `OverlapRelation` 只能由两条独立、角色相反且顺序反转的 authoritative edge 唯一绑定；它保存严格为负
  的 signed-gap interval，并以 `delta = W - pitch + signed_gap` 进入同一次 prefix 传播；
- 任一 adjacency 的 band、角色、physical edge 或 ordinal 存在多个解释时，整条 placement 保持
  `adjacency_relation_unresolved`；不能由相邻宽度、bleed 或模板先验猜测；
- 未登记的反序边、跨零 gap、coverage 不完整或 separator material 竞争不能取得 Overlap 权限。

黄金物理诊断表明 source pitch 通常稳定，而实际 separator 宽度可在同一 source 内变化；因此 pitch 是
共同 lattice authority，separator 宽度只拥有其已直接证明的局部 advance，不能反向改写全局 W 或 pitch。

名义间距为单值时，初始搜索仍使用原模板。固定映射残差不相容、直接坐标均有整源权限、每格均有
实测锚点且至少两格直接量到两面时，`template_lattice_authority.py` 可独立核验 P−W。要求原锚点共用
参考测线，原证据组和绑定支持组分别独立。将 (0,−1,1) 乘以原三秩估计矩阵，按联合系数的符号对
每个完整坐标区间及其自身拟合残差传播一次。只有联合下界严格高于名义间距并与原 W、P 范围相容，
才用该区间重拟合原角色。身份、整数格偏移、片夹和源域检查保留。重拟合不满足残差或原映射时
保留原反例。成功记录 `direct_lattice_refit` 和 `native_width_pitch`。三列估计和身份核对按角色数
线性增长，计入原固定候选投影。局部精修后须先复核短边的独立权限，无权坐标保留在投影账本。
邻接同时有实测分隔和未实测间距时，从原锚点上限复算联合间距证明。仅为完整原锚点映射登记一份
受原假设上限约束的配方。首次迭代用该映射联立局部间距，再逐格匹配、验算和竞争。仍至多四次
匹配求解，不改变其余种子的间距，不向补入的边授予锚点权限。

具备校准 Grid 时，同一独立材料周期组的至少三个中心若包含上述原生间距证明，应保留其全部原边对。
第 `i` 处分隔中心满足 `C_i=A+(i−0.5)P+W/2+sum(d_j, j<i)+d_i/2`。固定映射须保留同序号的两侧
独立 phase anchor，才把全部中心及各处独立实测间距送入同一次 Grid 求解。原材料组可约束这类局部
间距，即使实测宽于名义间距。候选的角色、序号和竞争资格仍按原规则核验，初始搜索使用编译的物理范围。
报告回链原材料组、各生产范围和完整拟合成员。

Contact 与 overlap 始终属于 challenge。Challenge 是运行前的评测角色，不是终态：标准 detector 与
Gate 能唯一证明安全时可以 `approved_auto`，证据不足时 `needs_review` 同样合格。Contact 与 Overlap
都只在同一模型中由完整证据闭合，不以普通 Grid、基础 bleed 或强制批准替代证明。

### 7.1 Adjacency continuity、Contact 与 Overlap

`photo_geometry/template_adjacency_topology.py` 是逐 adjacency material fact 的唯一 owner。像素 query、
trace 与 coordinate coverage 在 placement 前候选无关地登记和执行；`AdjacencyContinuityObservation`
只在 selected candidate 上把这些既有事实按 ordinal 映射一次，因此它是 candidate-bound ledger，而不是
新的 detector、winner-specific requery 或第二次 TIFF 读取。每个 adjacency 恰有一个 observation：

| 已登记事实 | Continuity 结果与权限 |
|---|---|
| 唯一 END → separator material → START，方向正确且正 gap | `separator_material`；保存 direct gap；需要约束 suffix 时形成 measured `SeparatorRelation`，新 endpoint 只作 local refinement |
| 同一 authoritative physical edge 唯一绑定 END 与下一张 START，走廊完整且没有 separator 竞争 | `contact`；授权一份 `ContactRelation`，signed gap 精确为 0 |
| 两条已登记、独立且角色相反的 authoritative edge 满足 `START(next) < END(current)`，走廊完整且没有 separator 竞争 | `overlap`；授权一份 `OverlapRelation` 和严格为负的 signed-gap interval |
| 合法走廊完整覆盖，且没有直接反证 | `no_counterevidence_observed`；允许既有 Grid 保持 `local_delta=0`，但不冒充直接 separator |
| 已登记 material 在不同高度区域不能一致闭合 | `separator_material_unresolved`；本 owner 不否定已经有权限的有序直接边，但不能授予 material/local-advance 权限 |
| 多个或互相冲突的 band、band 角色冲突，或 signed-gap interval 跨过 0 | `adjacency_continuity_unresolved`；Gate 阻断普通 adjacency |
| 两条反序直接角色没有对应的 candidate-independent overlap observation | `overlap_observation_unavailable`；不能由 selected geometry 临时创造 topology |
| 合法走廊未被完整登记和执行 | `coverage_incomplete`；继续由逐 adjacency coverage 合同阻断推断 |

材料不可用与材料反证不可混淆：前者只表示这份 material observation 没有 authority；后者表示当前普通
separator 解释与直接坐标冲突。`template_residual.py` 只接受 `separator_material` 产生 measured relation；
`no_counterevidence_observed` 只维持 unobserved nominal Grid，不能调整 native boundary。Ledger、依据、
覆盖 query、直接角色、signed-gap interval、projection outcome 与 typed failure 全部进入 report/Debug；
当前 report 不保留旧 schema 兼容路径。

`photo_geometry/template_contact.py` 是 candidate-independent 共享边观察的唯一 owner。它只读取已经登记的
long-axis edge ledger，不读取像素：edge 必须具有 source-wide 或 aggregate-union 坐标权限、允许
START/END 角色，且不属于任何正 separator band。同一位置若还有另一条独立 authoritative edge identity，
即使该 edge 已被 separator material 拥有，也会取消共享边的唯一性；多种 adjacency 映射同时合法时产生
`adjacency_topology_ambiguous`。被选中的 Contact 仍须通过逐 adjacency coverage、direct-role、source
containment 与完整输出预算；完整测量 receipt 不能代替该 adjacency 的走廊覆盖。

`photo_geometry/native_contact_material.py` 为已登记共享边独立核验照片内部纹理。共享边须位于两条原生
直接角色边内侧。两侧须有连续暗色分隔材料，首末格可以使用与真实 TIFF 外缘连通的暗色片基。两侧边距
必须容许一格，并排除容纳两格；纹理测量覆盖完整原峰及斜率边界。至少两个原采样区域都有同号结构跨过
整段原过渡，其中至少一个区域还须有逐格二维纹理，响应门槛取自原图外缘。只有通过全部检查的共享边
才停止参与正式相位选择。原边、共享边登记与完整竞争投影保留供复核；其余竞争仍通过原连续性与输出
安全检查。追加测量只读取已完成相位投影且通过条带范围准入的解释实际使用的接缝。接缝须出现在原输入
或投影结果中，包含会参与裁决的残差失败与终端解释。基础纹理先在原测线周围复核，相同 TIFF 外缘窗口
复用响应门槛。基础读完后，如果两端独立材料已通过且原测线没有形成反证，可在原线的有效测线跨度内加密
读取。整段原生可行位置与角度决定读窗，沿原物理纹理单元的子格取窗，至少两个原采样区域须各有一列同号
纹理贯穿完整线域且每个单元都有二维内容。真实 TIFF 外缘为同次加密读取提供统一响应门槛；新测位置的身份
绑定原线，原峰及原线均继续保留。加密测量只使用先完成的材料和纹理读之后的余量，整带响应计一次，另按
完整候选窗数、线域顶点和最大窗面积预留工作与内存。准入后按原线、三区和两种网格对齐重建全部合法读窗，
累计法向长度为 S。沿用整段响应和原线投影费用，每个预留候选按每个顶点 512 次访问核算两遍几何，
窗口像素工作为 `128 × 4 × 测线步长 × S`。提前找到纹理也按全部合法窗计费。首次预检和内存峰值
仍按全宽上限，只有读完后释放未用余量。已开始的读取与相位保留共用原上限。普通报告重放
原查询、暗色连通、原测线和加密纹理窗口及费用；开发报告核对原候选范围和追加前的相位保留预算。
接缝追加预留使用此时仍存活的上游测量与相位对象。已释放的测量临时峰值作为同一源的独立历史峰值，
与追加测量峰值取最大，影响整源记录和上限核验。

`native_contact_photo_span.py` 可从实测的一张完整照片补足上述接缝反证。读区根据原 START、END、
有三区支持的原暗色分隔及对侧 START 的完整原峰确定。分隔片基色域取自三个独立区域的原峰内侧中心格，
先以必要色域条件过滤原像素，再对余下像素核验完整色域。两侧原边的所有原测线均须有双尺度三通道响应，
并分别接到同一画面和其外侧的实测片基。分隔对侧须接到另一画面。用同一原测线上的两端位置核验一格
物理宽度。每条疑似接缝的完整原峰须落入这张照片的同一连通域，原联立线域两侧各须有三个区域的完整
原内容单元。反证只排除这些已核验原接缝的解释，原始边和全部候选继续保留供复核。

若原竞争包含重叠解释，优先为它的实际两端复核稠密原纹理。两端各须有两个区域的二维纹理跨过自身完整
联立线域，且跨线分量继续属于同一张实测照片。只有满足这两项的重叠解释才因同照片反证被排除。读取、
分类、加密纹理和保留量共用已有源工作池。普通报告回放原暗带取样、测线、连通域和原内容格。
开发报告同时核对追加时的原竞争成员、原内容账本和实际余量。

`photo_geometry/template_overlap.py` 是 candidate-independent 反序边对的唯一 owner。它同样不读取像素：
只在既有 edge ledger 中连接空间相邻、角色相反、各自具有 source-wide 或 aggregate-union 坐标权限、
不属于正 separator material 且 physical identity 互不重叠的 END/START。提议不携带 ordinal；phase solver
只把同一对 edge 投影到有限合法 adjacency，selected continuity 再核对完整走廊、原 signed-gap interval 与
material 冲突。两条边来自同一 identity 时属于 Contact；内容连续或 selected geometry 自身不能创造
Overlap observation。

普通正 gap 的 Grid 只有一侧已绑定时，也核验该端点的唯一已登记 overlap 伙伴：伙伴尚未绑定其它
role、两端原角色正确、native 完整区间位于同一完整查询走廊内，且原登记 signed gap 严格为负时，
它是该 ordinal 的关联反证。只有下述独立原图分区可以排除这个尚未绑定的条件角色。仅凭单边缺失不能把
它登记为 `no_counterevidence_observed`。没有独立反证时，continuity 保留
`unbound_registered_overlap`、原 overlap identity 与负 gap，并保持 unresolved。候选投影在既有
Grid 求解后、压缩 best/runner 前拒绝这份普通解释，使用原 `calibrated_nominal_grid_conflict`；已经
生成的 overlap 解释继续独立竞争，不合并、不绑定伙伴、不改变 rank，也不覆盖其材料冲突或 Gate。
多伙伴、伙伴已绑定别处、原角色不符、走廊不完整或 native 区间超出走廊时，不使用此项关联反证。
每份 Grid 至多检查一次现有 coverage ledger，不增加求解、seed 或 fit pass。N_seed、R、Q、T
分别为候选、角色、原查询及 trace 数，工作上界为 `O(N_seed × (H + R × T × Q log Q))`，单次临时 coverage
与 identity 索引按实际项数计入原 phase peak receipt；全部候选仍受原 `H × max(6,R)` 上限约束。

投影只受未绑定重叠伙伴阻断时，先保留原投影和对应关系，完成原接触测量，再从同一预算发起一次
原图分区测量。整个投影池和后续一次相邻约束竞争使用同一份原图证据，不重复拟合或复测分区。
在筛选和排名前统一核验这些伙伴。未获反证的冲突仍保存原失败投影，依赖该投影的终端准入同时失效。
延后处理的候选索引、引用及关联项计入 phase 峰值。完整竞争、保留项、局部补边和报告复算同一条件角色。

只有全部成对登记分隔均贯通、两侧扫描轨有精确接点且每格画面均已核实时，才可反证未绑定的原生伙伴。
`native_overlap_partner.py` 要求直接边具备完整原峰、测线、位置与角度和物理直线域。有别名、联合连接、
聚合或额外材料支持时，保留原冲突。将全部原峰、完整位置和保护区间的并集沿短轴全幅投影，方向至少覆盖
正负最大可测角度，同时保留联合直线域的完整投影。目标照片的全部可达范围向两侧各增加半个局部核。
仅在两个闭区间严格不交时，按原重叠对、已绑定边、未绑定伙伴及确切角色登记反证。片带反向时一起反转
分区次序。已绑定的重叠解释、同一原边的其他角色和正材料冲突仍独立核验，不补边，不增加坐标或宽度权限。
登记按原边、峰、直线域顶点、重叠对和相邻数预付，先留足完整竞争的角色核验工作。普通报告复算反证及
竞争集合，黄金验证另从原 TIFF 复读分隔。报告 schema 为 290。

同一关联检查还核验普通 adjacency 遗漏的正材料伙伴。必须是原组件中唯一获权的三区域 separator
pair，只有一侧已绑定，另一侧未绑定别处；两端原生完整区间均位于同一完整查询走廊内。该候选还须
独立拥有目标 Frame 另一侧的直接坐标权限，observation 与 evidence-group identity 完全对应，三条线
共用同一 reference trace。只有原生可见宽度区间的最小值仍超过模板完整物理 W 上限，才构成反证。
偏窄的残缺曝光、区间相交、多伙伴、partial 材料或权限不足均不产生此项拒绝；不用 fitted W 或其它
placement 的 source W 缩窄上限。它不绑定伙伴、不改坐标或 rank，也不把宽度冲突解释为角色命名错误。
所有已生成的成功投影在 best/runner 压缩前对称核验；冲突以 `adjacency_material_conflict` 保留在终止
记录中，selected continuity 使用 `unbound_separator_width_conflict`。其余完整竞争、source W、输出
预算与 Gate 照常执行。该检查复用上述工作上界，无新增查询、seed 或拟合。

原生局部补边和最后一次 source-W 传播完成后，`assess_retained_phase_adjacencies` 对最终保留的
best/runner 分别重建自己的角色权限、完整 coverage 与 continuity，保存
`retained_adjacency_assessments`。只在 source W 与该 fit 的 placement identity 匹配时消费它；不能沿用
补边前的账本，也不能把 best 的 W 或角色权限交给 runner。`PhaseCandidateAdjacencyAssessment` 绑定
完整 fit；角色、原始观察或连续状态改变时，旧证明不再有效。Evidence group 只允许原 direct-role
owner 已定义的唯一 outer-material-only 转移，其余必须对应原 binding。连续 lineage 只继承数值
拟合依据的元数据时，证明随自己的 fit 更新，不重新求解或转移权限。

唯一已登记伙伴通过上述完整物理条件后，`RegisteredAdjacencyRoleAssociation` 显式保存已有端点的
role/observation、缺失伙伴的条件 ordinal、原 pair identity 与反证类型。正材料宽度反证保存完整原生
Frame-width 区间及完整格式上限；Overlap 保留原负间距。它是 `validation_only`，不补写缺失 binding、
不成为 phase anchor、不增加 rank，也不证明当前 ordinal 映射正确。两类已证明的关联冲突使该解释的
最终关联状态为 `contradicted`；其余覆盖或关系缺口保持 `unavailable`，不能当作硬反证。
已 resolved 的首选解释若在最后补边后被物理反证否定，则撤回资格并保留完整提案。仅否定一个
retained runner 不足以证明未保留的竞争池只有一个剩余解释，因此不取消原歧义或自动晋升另一份。

该重放每条 lane 最多两份，不增加像素查询、seed、local role lookup 或数值拟合；新增角色与邻接
检查数保存在各解释的记录中，完整账本和注册索引计入原 phase 峰值 receipt。H、R、Q、T 分别表示
原观察、角色、查询和 trace 数，工作上界为 `O(2 × (H + R × T × Q log Q))`。普通和 development
报告保存相同证明；验证器从原始测量重新生成每份角色权限、伙伴归属、native 宽度、覆盖和连续性，
拒绝删成员、借权限、缩窄区间或伪造 `supported`。

报告的 coverage 与 continuity 结构校验复用原 typed owner；开发报告另从完整原观察、角色权限和覆盖
账本重建 continuity。仅运行内分配的 observation ID 可按 ordinal 对应，其余物理字段必须一致，
不能删掉已存在的反证或伪造材料身份。

宽缓/低梯度 material 已在同一 registered baseline owner 内以多尺度 tone、uniformity、texture 与跨高度
一致性形成 typed observation。Contact/Overlap 只复用这些既有事实，不用 tone、texture 或 content
continuity 单独证明 topology，也不建立 enhanced-image 平行 detector。

异常 topology 继续使用第 7 节唯一 placement 模型，不建立“发布版式 detector”或第二套 Grid。当前
sum type 为：

```text
AdjacencyRelation
├── SeparatorRelation
│   ├── nominal（未观察，delta = 0）
│   └── measured(normal | wide | narrow)
├── ContactRelation
└── OverlapRelation
```

三种关系都保存一个有界 `delta_interval`，并继续由同一次 O(count) `local_prefix` 传播：

```text
signed_gap = next.START - current.END
signed_gap = source_pitch - W + delta
delta = signed_gap - (source_pitch - W)
```

正的 `signed_gap` 属于 separator，零表示 contact，负值表示 overlap。Measured `SeparatorRelation` 保存
直接 gap interval、两侧 observation identity 与 material identity；共享 W/pitch 改变时只重算其相关
`delta_interval`、canonical gap 和 derived `normal|wide|narrow`，不能改写直接证据或把 native endpoint 拉回
Grid。Unobserved `nominal` relation 才表示 `local_delta = 0`。`ContactRelation` 保存 END/START 共用的唯一
physical edge identity；
`OverlapRelation` 保存两条独立、角色相反且顺序反转的 edge 与 overlap interval。同一 contact 共用线
只能计作一份 rank support。

直接拟合按固定的实测邻接关系生成各格坐标。共享 W 与过片距离确定后，在
`template_phase_fitting.py` 中保留生成前缀的原有符号间距及对应修正量。相邻绝对坐标作差只复核
原间距和修正量的区间，沿用原代表值入区间的 `1e-9` 像素精度。`SequenceFit` 继续检查身份、
方向和前向几何一致性。避免不同相位下绝对坐标相减的舍入差异将同一实测关系拆成两项竞争。
校准 Grid 联合求解可在完整范围内给出自己的实现位置，仍由 `realize_adjacency_relations_at_role_positions`
回写该状态。连续性比较不增加近似相等条件，完整历史记录和区间并集规则不变。报告 schema 为 322。

材料登记的 `SeparatorBandObservation.gap_interval_px` 保留原统计拟合间距，用于原 material 分类和代表；
它不能作为两个 native 完整坐标的全部物理约束。`separator_material.separator_full_gap_interval` 按同一
原参考坐标、当前 direction 计算 END／START 完整位置区间的有向差，并与原 band 区间取 hull；独立连接
存在时使用其有效完整保护。Candidate 的 Grid 前关系与正式 continuity 共用这一 owner，不读取像素、
增加拟合／LP 或改变原材料与角色准入。全正范围才建立 measured relation；跨零时保留原 band、两端
身份和完整间距，记录 `signed_gap_crosses_zero`，不授予正间距，也不把缺证当成物理反证。
同一已绑定端点若已保留弱侧材料中心保护，正式 continuity 先将原 edge 的有效完整区间与该
`SequenceRoleBinding.full_position_interval_px` 取 hull，再计算材料 gap；不能因重新读取原 edge
撤回已有保护。该传播不消费 model／template 推导区间，不改变原 fit 坐标、角色或独立坐标权限。
关系身份核验保持完整 gap，未通过的原解释继续保留；每邻接至多两份临时区间随本次计算释放。
`AdjacencyContinuityObservation.canonical_signed_gap_px` 显式保存原 band 的拟合代表；完整误差变宽不能
用 hull 中点重选代表。该标量须在完整范围内，正式 separator 缺失它即无效；未解决材料仍可保留原代表
作为诊断。报告从原父证据重放完整范围及代表，不把统计区间、物理包络和拓扑权限互相替代。
新增工作仅为每原邻接的固定次数区间算术和一个标量，继续使用原投影／邻接工作和存储上界。

已登记分隔的两条亮度边各自须有唯一连通分量接回所有原峰，且满足三区测线覆盖。两面联合
直线域在参考线间距为正、向整条扫描两侧投影时仍可能相交，才可复查同一处原始 RGB。按原
格宽分别取各通道中位数，同一核比较两侧均值，每通道须同时达到原方向一个原码值。每条亮度
边内的三通道共同响应须有唯一连通分量接到所有原峰，并经过每一条登记测线。经过的每列都
保留该亮度分量内全部同号共同响应的外包，包括与主分量分离的响应。按原半格倾角和过渡核
扩展后继续约束原亮度直线域。任一侧域为空、任一端间隔仍跨零，或中线区间不能包含原材料
间距时均不授权。整条间隔证明仅约束原边对，原位置保护保持。颜色与亮度共用像素，只计一次。

Contact 必须由同一 physical edge 唯一绑定 END 与下一张 START；Overlap 必须由两条独立角色 edge
及 `START(next) < END(current)` 的有界 interval 证明。内容连续只能否定普通 separator，不能单独证明
contact 或 overlap；存在多组合法解释时保持 `adjacency_topology_ambiguous`。只有唯一
`OverlapRelation` 与 realized overlap interval 相容时该处 Frame domain 重叠才合法；其它 adjacency 的
意外重叠仍产生 `fixed_template_mismatch`。物理 output polygon 保留重叠；仅 short-axis evidence 的支持域
在 overlap 中点分区，防止同一 trace 被当成两份独立 Frame 支撑。
Cross 支撑域与输出共用实际原生角色坐标及同一 W 补边；已有 Overlap 的实际 gap 和 delta 必须处在原
测量区间内，不要求它等于 Grid/model 状态的代表点。原关系 identity、区间与 model realization 保留，
未登记的重叠或超出原区间的实际状态仍拒绝，不能临时补造 Overlap。

现有 source W authority 已允许每个至少拥有一条直接 START/END 的 Frame 用同一相关 W 推导另一侧；
多张 Frame 的推导共享一份相关状态，不能当成多条独立证据。Contact 转授的反角色以
`shared_contact_edge` 单独记录：它在给定 Contact 解释内拥有坐标，但不能反向支撑 source W。
原始角色或独立 separator 证据已经成立的 Contact 一侧仍可参与完整 Frame 测量；Overlap 两侧继续排除。
至少两组完整 pair 必须既不共享原始 observation，也不共享 evidence group；全部合法 pair 仍保留并形成
保守宽度 hull。弱线让位与测量共用同一原生 pair owner，不能在消费端再次整体排除 Contact。
W 不得凭空生成两侧都未观察到的 Frame、决定
topology、覆盖 direct native coordinate，或把 contact 共用线重复计票。无权 `LOCAL_REFINEMENT` 仍按第 6 节的
validation-only 合同让位。

### 7.2 Calibrated nominal Grid authority

`CalibratedNominalGridAuthority` 是 direct rank-3 之外的显式闭合路径。Format/count 编译时即建立同一个带
校准不确定性的默认 Grid；它是 primary generative model，不是 detector 失败后的 fallback。Grid 的存在、
完整 proposal、candidate eligibility 与最终决定属于四个不同事实：authority 只决定 proposal 能否成为
eligible candidate，不直接授予 `approved_auto`，也不建立第二套 placement：

```text
format-specific calibrated W/H/pitch intervals
+ 至少一个获得坐标权限的 direct absolute phase anchor
+ 每个使用 local_delta=0 的 adjacency 完整覆盖其合法不确定性走廊
+ 没有 wide/narrow/contact/overlap/conflict 等直接反证
→ Grid 可以生成完整默认 proposal，包括 START/END 都未直接观察的 Frame
→ eligible placement 的全部相关可行状态进入 source containment、content veto 与固定框包含检查
→ 只有最坏安全包络仍合格才可 approved_auto
```

Format/count 提供一把有界尺子，但不能知道它应放在 TIFF 的哪个像素；absolute phase 始终来自直接
START/END、outer 或其它获得坐标权限的 anchor。Pitch、W 与 source scale 保留为同一相关状态，pitch
uncertainty 按离 anchor 的 slot 距离传播，不能按每格独立选择有利值；H 由短轴直接 authority 或有界
format ratio 路径闭合，并在同一 selected output 中联合受检验。直接 START/END、top/bottom 保留 native
coordinate 并收紧默认模型；直接 separator 的实际宽度继续只产生一次 local advance，不能被 nominal gap
拉回。Direct rank 3 仍是更强的完全直接闭合路径，但不是 Grid 生成缺失角色的唯一许可。当前
`template_runtime_model.py` 中的 `TemplatePlacementProposal` / `TemplateSourceProposal` 唯一拥有完整
pre-Gate proposal；`TemplatePlacementCompetition` / `TemplateSourceSelection` 只拥有 eligibility 与选择；
`DecisionGate` 独占 `approved_auto | needs_review`。Proposal 可以在后两层不支持时保留，绝不能冒充
selected output 或正式 TIFF。

Nominal Grid 的 anchor ledger 按 role 保存 observation identity。已证明的 `ContactRelation` 可让相邻
END/START 两个 role 保留同一 shared edge ID；两项对应关系都须保留，但仍只代表一份物理观察，不增加
独立 rank。重复 ID 只允许这一相邻角色对，solver、SequenceFit 与 report 均须核验同一 contact、原生坐标
和完整区间；无 contact、角色不相邻、重复超过两项或同 ID 坐标不一致均拒绝。Evidence 的 anchor ledger
必须与同一 fit state 一致。只有有效约束的联合不可行结果才映射为 `calibrated_nominal_grid_conflict`；
schema、身份校验或求解器错误必须传播为实际错误，不能伪装成物理冲突。
输出联合投影必须重放同一 fit state 中全部 phase anchor 的完整 native interval，并保留共同 scale、
W/pitch 与 measured-gap 约束；model/native 的边际 hull 不能替代这些原生联合约束。每个 anchor 的
role、observation ID 与 `PHASE_ANCHOR` binding 均须一致，缺失、换绑或降为 local 时拒绝该状态。
这些约束属于原 Nominal Grid，不增加 direct rank、global-lattice constraint ID、solver 次数或物理观察；
原生双侧 Frame 的真实局部 departure 仍由各自完整区间与原输出保护核算，不拉回精确 Grid。
原生 role 差分先消去双方共用的 local prefix，再传播两者之间的 advance 区间；同一前缀不能作为两份
独立不确定性重复相减。单次配对投影仍最多四轮、`O(R²)` 工作和 `O(R)` 临时区间，不新增求解器调用。
Nominal 投影还须核验全部保留的 native 双边 Frame：其完整原生宽度区间若与完整 compiled physical W
范围不相交，即使 Grid 的 LP 非空也属于物理冲突，不能取得资格后才在 placement 组合时丢失提案。
该检查不使用更窄的 source W，不把 native 代表点当成精确约束，也不要求各 Frame 原生宽度相等；区间
仍相交的真实局部变化继续交由原有完整联合包络与输出检查处理。失败候选保留原 typed projection，
既有有界诊断 runner 路径继续保留完整 pre-Gate 提案。

逐 adjacency coverage 必须覆盖当前 placement 的完整合法走廊；“所有 query 都执行完成”或“没有检测到
edge”不是 normal adjacency 的充分证明。直接角色反证和已证明 local relation 优先于 Grid，coverage
incomplete 次之。完全未观察 Frame 不是 failure kind；它作为
`CalibratedNominalGridEvidence.unobserved_frame_ordinals` 的显式 provenance 保留，并由联合 W/pitch/scale/
local-delta 包络承担全部不确定性。多个相邻局部偏差可能在全局 anchor 间互相抵消；这类风险由逐
adjacency coverage、typed counterevidence 和最坏输出包络处理，不能再以“是否直接看到某条线”替代
真正的风险评估。

最小真值表：

| calibration / anchor | adjacency coverage | 直接反证或局部异常 | 联合输出结果 | 终态 |
|---|---|---|---|---|
| supported / supported | complete | 无 | 尚未评估 | Grid proposal 进入统一安全评估；允许完全未观察 Frame |
| supported / unavailable | 任意 | 任意 | 任意 | `nominal_grid_phase_anchor_unavailable` → Review |
| supported / supported | incomplete | 无 | 任意 | `adjacency_observation_coverage_incomplete` → Review |
| supported / supported | complete | wide/narrow/contact/overlap | 与 relation 相容 | 直接 relation 修正 Grid；不能保持普通 `local_delta=0` |
| supported / supported | complete | coordinate/material/conflict | 任意 | 直接 evidence 优先；冲突路径 Review |
| 与 direct coordinate 不相交 / supported | complete | 有 | 任意 | `calibrated_nominal_grid_conflict` → Review |
| supported / supported | complete | 无 | source containment、content veto 或固定框无法包含完整可见物理包络 | 对应 typed Gate failure → Review |
| supported / supported | complete | 无 | 全部通过 | 才具备 `approved_auto` 条件 |

Nominal pitch 使用冻结 development gold 的 source-level calibration：只接受 nominal source 中一个
separator 两侧均为 `directly_visible` 的完整 adjacency，每个 source 至少两次测量，先取 source 中位值，
再取跨 source hull 并向外量化到 0.05 mm。当前注册值为：

| format | pitch interval | source / measurement |
|---|---:|---:|
| `135` | 37.65–38.20 mm | 44 / 198 |
| `half` | 18.70–19.05 mm | 11 / 98 |
| `120-66` | 60.05–62.55 mm | 26 / 52 |
| `120-67` | 73.40–74.45 mm | 3 / 6 |

`xpan`、`120-645` 和 `135-dual` 当前没有独立合格 pitch calibration，因此该 authority 为 unavailable；
不能从其它 format 外推或建立 format 特例。

`formats/__init__.py` 唯一拥有 calibration identity 与毫米区间；
`template_nominal_grid_authority.py` 唯一编译 prior、求解相关 envelope 并建立 evidence/selected authority；
`template_phase_projection.py` 只让同一 candidate 使用该 envelope，`template_phase_refinement.py` 负责 selected-only
权限与 typed failure，`template_feasible_geometry.py` 把相关状态传播到输出包络。Report 与 Debug 显示
calibration identity、参数依据、精确 anchor role、nominal Grid、direct correction、逐 adjacency local
delta、逐关系 coverage、counterevidence、完整未观察 Frame、最终联合包络、工作量与 failure。该路径保持
`O(count)`，不增加 TIFF query、样片特例、format denylist、fallback、第二 Grid 或未经校准的 score。

## 8. Cross、outer 与固定 H

Cross 寻找能够确定短轴 offset、fixed H 和局部连续性的直接证据。片夹短轴尺度与画布只编译有界
top/bottom 测量 corridor；片夹短轴中心不参与最终 aperture/support 选择、边界位置、fixed-H 推导或
输出 deskew。

### 8.1 `APERTURE_PAIR`

Photo aperture 的候选必须有正确 top/bottom 角色、外侧背景、有限位置、完整局部方向依据和固定 H 闭环。
方向依据为原共同方向，或第 6.4 节严格限定的同照片独立原生边证明。后者的 AP 可行状态仍为 `(T,B)`，
最终 footprint 分别保护两侧各自的原 joint／raw 与方向；不增加共同 slope、旋转或自由四边形。
允许：

- 直接 top + bottom；
- source-wide 单侧 direct anchor + 固定 H 推导 opposite；
- 一个 role-authorized direct binding 在 selected frame domains（数量至少为 3）中逐一有
  direct trace 时，即使 aggregate independent support 只有 2 个区域，也可以作为固定 H 的
  单侧 anchor；这只适用于同一个 binding 的 template-wide domain coverage，不降低普通局部
  two-region edge 的要求；
- 同侧多个相距较远且物理相连的 fragments。

原始整源区域不足时，第 6.4 节的完整 `photo_domain_support` 可独立证明全部 requested 照片内的
三区域支撑及正确外侧角色；单侧 anchor 仍须满足原独立连续性与完整纵向投影检查。

单侧 opposite 的 H 有且只有两种 typed basis。`SourceScanGeometry.height_state` 是
`calibrated_format_height` 的 canonical owner：它由 format 设计 H、黄金校准的统一 mixed guard 与两轴共享
扫描尺度形成完整 interval，不是零误差常量，也不依赖 source W。Source W 与 format-specific ratio 能闭合
时，`aperture_aspect_ratio` 可以进一步收紧同一 H；它不增加独立 rank。`CrossFit.height_inference_basis` 与
inferred binding 的 `CrossEvidence` 必须一致，Debug 和 report 同时显示 basis：

| 单侧 anchor / H 事实 | cross 结果 |
|---|---|
| 唯一 source-spanning 或完整 selected-domain direct anchor；ratio supported | 使用有界 ratio H，`aperture_aspect_ratio` |
| 同一唯一 anchor；source W/ratio unavailable | 使用完整 calibrated format H，`calibrated_format_height` |
| 同一 anchor；ratio 与 format H 或固定框容量冲突 | 保留 calibrated-format-H proposal 与 typed ratio failure；不得成为 candidate |
| anchor role、方向、独立区域或完整 domain 不足 | 不生成单侧 cross；`independent_support_unavailable` |
| 多个非等价完整 anchor | 保留 best/runner，`non_equivalent_fits`；不得按 residual 或 support 选 winner |

这条路径不会让 format H 覆盖两侧 direct native coordinate，也不会把 nominal H 重新登记成 pixel
observation。完整 H interval、anchor line uncertainty、local departure、bleed 与 source containment 继续在
统一输出包络中受检验；黄金报告可以把已生成 proposal 判为 unsafe，但 eligibility 和正式输出不得因此被
伪造为 supported。

原始 Huber 直线拟合先将 trace 减中位数，再除以 `max(1 px, trace span)`，响应坐标同时减自身中位数；
两参数分别表示跨完整源跨度的像素变化与参考位置上的偏移。最大物理斜率按同一尺度变换，结果还原
原图 slope／intercept 后才计算 residual、筛选和保护。原等权损失、像素 delta、容差、128 次迭代上限及
完整原点保持，不因数值尺度增加物理自由度；该变换复用原 trace／响应缓冲，最终 residual 从原始
测量值重建，不增加像素读取。完整并集的内点仍须通过原有全部 raw 约束及物理多边形顶点的
first-order gap，数值终止状态不能替代此证明。

Cross registration 是同角色边界 family identity 的唯一 owner。Transition tracking 可以先产生多个局部
fragment；初次拟合允许一个独立区域内至少两条不同 trace 成线，保留原始区域数与角色假设，其余梯度、
材质、方向和残差条件不变。照片边界角色授权仍要求至少两个原查询空间区域及正确外侧背景；单区域假设
不能仅凭该原始假设移动裁切边、成为外侧角色反证或阻止缺边精修。Selected domain 的数量不能提升
原始实测区域数；独立原生照片范围证明作为单独 typed permission 保存，不重写该计数。
Registration 把投影坐标与完整方向区间相容的同角色 observation 组成有界 component。先用全部 raw
物理区间、原 bend allowance 与方向上限检查完整 component 的直线可行域；非空时保持整组。
只有整组物理不相容时，才以原有至少两区域的 observation 建立相容 anchor group；单区域 fragment
只在与一个固定 anchor group 相容时加入该组，多组相容或无组相容的 fragment 全部保留为剩余组。
每组一次提交全部 transition 并集重拟合；任何失败都保留该组全部原 observation，不能按拟合效果挑子集。
Anchor 分组不读取背景角色授权，不新增查询或测量阈值。每条 observation 恰有一个去向，原先完整
refit 成功的 component 不会被拆分；最终合并继续要求至少两个独立区域：

| registration 事实 | 结果 |
|---|---|
| 一次 robust refit 精确保留完整 transition union，且未触发下述覆盖保全 | 合并为一个 canonical observation，`state=supported` |
| 完整数值成功、成功观察已与某原成员逐值相等，但消费原成员会丢失既有完整原生路径覆盖 | `canonical_coverage_retention`，保持 `state=supported`，保留该组全部原观察 |
| refit 丢弃任一 transition 或无法成线 | 全部原 observation 原样保留，`complete_transition_union_refit_rejected` |
| 只有一个 observation | 不建立多余 family record |

覆盖保全只消费真实 `PreparedPhotoFrameCrossMeasurements` 的完整两侧 `NativePhotoPeakAssociation`。
原 core 必须已有普通稳健拟合 receipt、原角色正确外侧背景、三区域、完整贯通与原联合域，且 raw 是
某 eligible 完整路径的子集。仅当成功并集与路径 raw 互不包含、会使上述原覆盖消失，且成功观察与
组内某个原观察的身份、几何、receipt 及其余字段全部相等时，才使用
`CrossBoundaryFamilyUse.CANONICAL_COVERAGE_RETENTION`。该 family 的数值成功、完整并集和 final
身份保持；全部原成员逐值保留，不贴 conditional 标签，不把约束拟合、缺证或非贯通片段升级。
生产 scoped 登记还须有两侧完整原峰来源：原 capture 已启动、未超界，原始点与 peak reference 数量
逐项账本一致，且保有原 group。缺少这项来源时继续原登记与 Review，不为保全重读像素或扩大预算。
`native_peak_coverage_path_indices` 精确回链该侧全部触发路径；普通报告从原 scope、query 和峰账本
重放，不接纳全图借用、外部路径、删成员、同身份换几何或缩减费用。
普通报告优先复用既有 native continuity 或支撑连接证据中的完整测量父项；存在覆盖保全且两处均缺少时，
`native_coverage_replay_measurements` 仅补一份原 `CROSS_BASELINE`／`TOP_CORRIDOR`／`BOTTOM_CORRIDOR`。
Baseline 持有原 normalization 来源，不能由两侧查询或筛选后的测点临时补造。
新用途的普通回读还须有真实 baseline origin 与两侧完整 peak references；空来源账本不能仅凭外层
source 字符串取得原测量身份。
三份原对象本来由 lane reconstruction 持有至报告，不新增像素或响应数组，也不构造筛选后的伪测量。
外部验证器核对 source、query、完整 normalization 与 scope，使用原 membership／coherent 预算重放
同一 prepare／register／coherent owner，并逐值核验每份完整登记；不能仅比较报告里互相同步修改的对象，
也不能按 scope 身份略过一份不同的副本。该重放只属于报告验证，不在生产 DTO 构造中重复拟合；新增
序列化范围受原三份完整测量约束，报告写出成本仍纳入正式生产计时。
写入视图转换原生类型时同步识别覆盖保全枚举。没有该枚举时直接生成空的回放字段；存在该枚举时，
仍逐 lane 核对完整字段及原测量父项。外部验证器继续从已写报告独立检查全部登记副本。

成功并集本身已是原成员，因此保全不新增 canonical 观察身份：原分区每组输出不超过原成员数，
canonical pass 全体仍不超过 R，原 `3R`／`2R` 拟合及全部 membership、Cross 上限保持。保留成员会
改变后续真实分组、原子全集和竞争；所有成员及完整物理域都进入原 Cross 评估，不能只传 best／runner，
相关原始点和 trace 不增加独立票数或尺寸 donor。没有新像素、路径或目标并集重拟合。
令 P 为该照片两侧全部原点数、L 为两侧 eligible 路径总数；拟合前在原资源 owner 另预留
`128(R+1)(P+R+1)(L+1)` 元数据访问，以及
`4096+128(R+1)(P+1)+64RL` 字节的集合、临时槽与路径索引共存量，L 为零时不启动该处理。
返回后的路径索引、观察和 binding 按实际存活量进入原前缀，不把阶段预留当作免费常驻池。
完整覆盖仅恢复登记前提；角色配对、完整竞争、共同窗口、内容与整源安全仍分别检查。

同一 registration owner 随后把上述 canonical observation 作为不可拆分的输入，再生成有条件的
分组解释。每条 trace 只能贡献一个不同 transition；完整 component 不相容时，沿用同一 anchor
分组规则，把每个单区域 fragment 加入全部相容的固定 anchor group。每组仍只检验完整 raw 并集，
不枚举子集、不根据 refit 结果删成员；相同并集复用一次原稳健拟合结果。只有完整并集重拟合成功
才追加 observation，所有 canonical 输入继续原样保留。失败记录没有 final observation，原始成员仍在账本。
`CrossBoundaryFamilyUse.CONDITIONAL_PROPOSAL`、逐成员 transition group 与 binding 的
`conditional_family_ids` 共同记录这项条件。空间覆盖和完整 refit 不证明分组身份已经闭合。
原两阶段 registration 完成后，对已登记但未保留完整并集的分组，再进行至多一次完整物理约束 Huber
拟合。它保持原等权 `0.05 mm × scale` 损失尺度、逐点 physical interval、`0.10 mm × scale` bend
allowance 与 4° 方向上限，绝不检索 raw 子集。先复用原拟合中满足全部约束的完整解；否则在已有联合
位置/斜率多边形的每条边上，按 Huber 导数的有限分段线性事件求最小值。最终从原始点重新计算 loss、
gradient、全部顶点的 first-order gap，并要求 `gap <= robust_fit_tolerance × cost`，不设 cost floor；
零 loss 必须逐点零残差。原始约束再检查只使用现有 `1e-9 px` 闭集算术容差，不增加物理 allowance。
这是浮点数值核验，不是严格舍入认证；缺少可核验的内部最优点时，边扫描可能明确拒绝可行分组。
新增解只生成有条件 observation，不提升 canonical family 权限。原拟合未保留全员也不证明物理边界
必然属于不同 family；两项验收事实分别保存在 `BoundaryFamilyFitReceipt`。同一并集的 canonical
失败记录与 conditional 成功记录共用一次数值结果，账本按完整 raw union 去重计数。新增线与 family
使用独立编号前缀，不改变原有两侧 registration 和后续精修的编号顺序。
未触发覆盖保全、完整并集已经成为 canonical observation 的 family 只保留该 observation 与 receipt，不再持有后续
不会消费的原拟合数组和 prepared points；未通过 canonical 规则的 family 仍保留全部原输入及稳健
拟合，供上述完整约束精修使用。同一并集的局部索引直接使用原不可变 `ObservationId` tuple，
不另复制字符串键；原数值 LRU 的容量及 source 结束时释放规则保持，不据此新增可用内存或权限。
完整并集仍不成立的有条件 family 可以进一步保留完整原子的归属解释。原 canonical observation
不可拆分；该 family 中全部至少两区域的 observation 同时固定为 anchor，其余原子只作为整体加入。
在这个固定原子宇宙内，以同 trace 不同 identity 冲突和完整物理域为空作单调剪枝，完整枚举所有包含极大集合。
确定性 include/exclude 搜索分别保留强制、待选与此前排除的原子。完整待选并集可行时，逐一检验此前排除
原子的单扩展；均不可行才闭合该极大解释，否则拒绝这份非极大解释。完整并集不可行时才分支，加入
原子后仍用同一联合原始物理域过滤待选及排除集合，不以成对相容代替联合可行性。
同一 scope 的原子、anchor、原始 transition、query 与尺度固定后，初始／分支过滤和极大性扩展可以
按原整数 mask 复用已完成的完整 raw 核验布尔结果。True／False 均保留，结果与完整 mask 一一对应。
Anchor 与真实 whole-union 查询继续实际核验，
预算耗尽、异常或未完成的检查不得进入缓存。
同一 scope 余额允许时，可保留前四个原始 interval 完整裁剪后的联合顶点或空集。四项命中且
非空时，才可核验接下来的四项。长表须匹配完整八项。每次复用均要求有序区间、斜率范围和
reference 完全相同，后续约束逐项照常核验。普通及逐照片精测预留 `512+3072C` 字节，C 至多
32。两表各按写入先后置换，长表上限 E=⌊C/4⌋，每份占两单位，短表上限 C−2E。长表独立保存
完整键和最多 20 个顶点，短表最多 12 个。报告分表登记查询、命中和实际占用条数，置换次数为
未命中次数减占用条数。每次查询对应四条输入，仍逐次计入实际裁剪和完整集合的 4096 次核验额度。
结束、耗尽或异常均释放两表。
上述三类用途在原 memo 未命中后，可先核验完整 raw union 是否存在同 trace 的不同 transition。索引分别
按精确 raw identity 与 trace coordinate 建立 30-bit 分词位集；合并后两者基数相等，才继续原完整物理核验。
共享同一 raw 不构成冲突；不同 raw 共用同一 trace 才拒绝。前置拒绝不写入物理 memo、不计实际访问 V，
并按初始、分支、极大性用途分别计数；通过不授予任何资格。Anchor 和真实 whole-union 不走该前置。
索引只在同 scope 内存活，不能缓存子集、借用其它 scope、用成对相容替代共同域或增加原核验额度。
极大性只表示无法再加入一个完整原子，不证明成员身份或角色权限。
无独立 anchor 时明确记为不适用；多个 anchor 联合不可行时不删除任何 anchor。搜索不读取拟合结果、
背景角色授权、黄金或 placement。已有 raw union 不重复物化；新 union 的不同成员解释分别保留来源，
只共用一次完整数值拟合。每份新 family 绑定其原始未解决 parent，原 raw 和全部原 observation 继续保存。
同 lane 两侧及全部 family 共用至多 4096 次实际完整原始集合核验；anchor、初始及分支过滤、完整并集与
极大性扩展的实际计算均计入该额度，查询与证明复用另外记账。访问前检查预算，任一 scope 耗尽时整批不添加新线，
不能输出此前完成的搜索前缀。全部搜索完成后，以每角色原 run 数 R、原唯一 family 拟合数 U、原约束
拟合数 C、新唯一 union 数 K 预检 `R+U+K <= 3R` 与 `C+K <= 2R`。两份独立登记且测量完整的全图
`TOP_CORRIDOR`／`BOTTOM_CORRIDOR` 使用同一原始测线、轴及比例时，可使用两侧合计的原始上限。
预检同时按各自原峰池大小核对新增拟合访问量，保持原两侧
预算之和。报告保存两侧原峰池大小，由原查询重放。逐照片登记继续逐侧预检并累计原有 prefix。
新增拟合都通过预检后才开始，失败保留完整解释及明确的不可用结果，不根据成功次数截取前 N 组。
`template_family_membership.py` 唯一拥有搜索、极大解释和拟合预检类型，registration 仍独占物化与权限。
`MembershipReceipt` 保存原观察全集、全部 parent scope、原子与 anchor、完整极大解释、状态和工作量。

全图共用原测线时，已释放的搜索暂存可存放原峰身份与输入顺序索引。对两池合计 P 个峰，全部
已存 scope 加 `16384+224P` 字节不得超过搜索实际峰值。每侧峰池 p、各新增唯一并集大小 n，
按 `2p+Σn(8+2×bit_length(n))` 预付建表、查找和排序。仅低于重复全池开销时取代该侧的
`pK`。数值拟合恢复原查询顺序，登记 run 时按原观察顺序。原始及反证后的整批均从全部并集
重新计费，保留两侧合计上限、拟合次数和约束次数。逐格查询不借该索引。

全图两侧原查询同源同测线、全部固定 anchor 搜索完成且原批次拟合超界时，可用独立端格原接面对
单区域、未获角色权限的直接短边做反证。端格须已由两端实测宽度和唯一高度定位。只取该端格原测线上
直接成对的上下接点，不用补测、接回的原列或其他照片的接点。原峰完整区间向两侧外扩原拟合容差，
上下接面各外扩联合直线所用的过渡间隔，二者之间仍须严格留有一个过渡间隔及算术误差。至少两条
相同位置的原测线满足此条件，且相距超过最大取样直径，才能排除这个完整原子作为整条片带边界的解释。
这只否定角色，不改变原峰、原子、原始极大集合和粗测否决权，也不能给幸存者授予权限。

同一预检也可使用下文完整连通分区中的短轴原图格反证。两条路径均跳过任何 scope 的固定锚点。
只检查原极大集合中的原始可选观测。对一条可行直线，首尾原峰必须同时满足各自完整区间和拟合容差。
两测线之间按同一斜率的线性关系插值最外界，外侧按原最大倾角外推。对上边取最低可达坐标值，
下边取最高可达坐标值。外扩拟合容差、两个过渡间隔和算术误差后，同侧至少两个严格分离的原图格
仍整格落在画面外，才能否定该全图角色。每格须检查长轴两端的像素外沿，不用中心点代替整格。
此时反证登记原查询、两条测线和完整投影，端格序号为空且无端格接点身份。

固定 anchor 的完整可行集对移除可选原子封闭。对每份原极大集合只移除被反证的原子，保留不同结果，
用成员到集合的位集求交，只去掉有严格超集的结果。每个可行解均可扩展到某个原极大集合，因此新出现的
极大组合也要全部拟合。原批次和新批次分别按完整唯一并集预检，只有新批次满足原两侧三项额度才物化，
求解器仍须逐组覆盖完整原峰。原状态、原域访问和逐照片登记不变。报告保留端格、原查询、上下边身份、
逐原子反证测线及各 scope 重算后的极大解释。开发报告从原查询复算，普通报告从登记的原观察和端格读数复算。

若已按下文核实片端余量及三区独立画面序列，可用 `uniform_ends` 复核完全位于照片之外的孤立弱线。
对端格全部画面读数取最外侧，再向外延伸 `D=W上界/cos(4°)+2(g+T×tan(4°))+1e-7 px` 并向外取整，
T 为短轴长度，g 为半局部核。到该扫描端最深接点内侧一个过渡间隔之间须超过 W 上界及两个宽核。
该带从第一条到最后一条长轴测线之间的每个像素必须为完全一致的 RGB，至少一通道为零，且每通道
均低于扫描背景下限。与片端原测线和中点的共同部分至少为一宽核，全部逐点一致。矩形及单一 RGB
无损表示该区间。没有覆盖所有指定照片的画面证据时，空白、暗区和源边无法单独建立此证明。

只复核原全图批次超界时单区域、无权限、非固定锚的直接原子。逐线向两侧各加一个长轴宽核仍在
该带内，首末测线相隔超过两倍宽核。原峰完整区间加上述净距仍须在该带短轴内域同一侧之外。
保留连续贯穿、外框配对、粗测约束和轨迹、逐照片与连贯角色证据。反证不删除原观察、不更改格数、
源域、保护范围、尺寸或局部复核义务。完整重算极大集合和三项预算。按原图格路径的两条极端测线
计费，另计每条原测线与每个已证实片端各 128 字节。

以原 scope 保留量（含前缀）P、原测线数 T、观察数 O、极大集合数 G、集合成员总数 L、各 scope
原子数之和 A、scope 数 S、各自原子数和集合数 Aᵢ、Gᵢ 预检
`P+16384+512(T+O+G)+64L+maxᵢ[(512+40ceil(Gᵢ/30))(Aᵢ+4)]+256S+16T(A+4)` 字节。
关系位集逐 scope 释放，投影结果全部共存。原图格路径 T 取每条反证的两条测线，另计
`128×(全图短轴测线数+全部尝试格数)` 字节。总量不超过同一批已登记搜索的实际暂存峰。
关系重算按成员逐项遍历，每项位运算最多 `ceil(Gᵢ/30)` 个字。
原峰位置只逐项读取已有区间，不追加物理域访问或像素读取。额外保留量为 4096 字节加每项反证
`256+8×测线数`、每个 scope 128 及每个新集合 `96+8×成员数` 字节，计入后续同时存活量。

已独立准入的逐照片登记另处理 anchor 相容不具传递性的完整实测 component。原 canonical 分区和
完整并集拟合保持；`CrossAnchorCompetition` 单独冻结全部不可拆分原子、raw group 和至少两区域的
候选 anchor，不伪造失败 family。该 parent 的 `anchor_policy=alternatives` 将全部原子作为待选项，
完整枚举非空包含极大集合，仍用完整 raw 联合物理域及同 trace identity 冲突核验。没有 anchor 的
极大集合也必须保留；只要存在这种集合、空结果、未完成 scope 或未获独立投影的成员，输出覆盖即
不成立。`has_only_anchored_maximal_groups` 只缓存构造时核验的完整非空集合事实，不授予角色或输出权限。
新增条件 family 分别用 `membership_parent_competition_ids` 绑定该 parent，旧失败 family 的
`membership_parent_family_ids` 保持原语义。两类 parent 共用原 4096 实际 visits 和 `3R`／`2R`
整批拟合预检，失败不输出前缀。独立 candidate anchor 不等于必须同时成立的 anchor。
此能力只由完整 `PhotoFrameMeasurementScope` 与两侧真实 `PhotoFrameMeasurementView` 进入；scope、
父查询、完整 lattice、轴、尺度和参考位置须逐项一致。全图及历史全图 registration 保持原
`fixed_all` 搜索，不接纳逐照片 parent。原始 raw 身份不改写；派生 parent、family、run 和 observation
由同一照片 namespace 冻结。回读重放真实 scoped producer，不通过无 scope 的全图 allocator 补配身份。
`COMPLETE` 只覆盖实际登记的原子、scope 与进入 solver 的投影，不证明 tracker 未保留的竞争不存在。
增加采样后，缺测步长、最近连接与整条 run 的信号均值都可能改变；原始点仍在而旧 raw 组停止生成，
不构成原解释的物理反证。采样改动必须另外对账旧解释，不能以新候选更少或新 membership 完成消歧。
最近连接或精修的身份稳定也不能代替完整关联证明；反例见
`Test/gold_analysis/h_contact_assessment_20260921/refinement_projection_audit.json`。
冻结观察必须恰等于最终 raw 账本扣除新增条件线与后续精修线；精修线数量和额外拟合次数也须对账。
Report 从原 query/transition 重放每个 scope，逐项核对实际计数；Debug 显示分组状态和访问次数。
这类线可以生成单独的待检查裁切范围，以 `family_assignment_unresolved` 标记其分组权限缺口。
Canonical best、runner、状态与 source H 由只含 canonical binding 的视图决定；附加提案不能替换它们，
在原全局工作量上限内不改变其批准结果；真实超界仍按统一 bound 拒绝。它不形成已获权 candidate，
单份条件提案不校准 source H，不充当缺边精修
anchor/opposite 或外侧角色反证，也不能通过排除另一组
候选间接消歧。Canonical 成员、全部 raw 并集、final observation 与条件标记由运行时和开发报告双向校验。
同一 pair owner 只枚举一次物理配对；canonical 选择和包含条件线的提案选择使用同一求解函数的两个权限视图。
仅在一侧 source-spanning continuity 需要另一侧完整域支持时，计算该侧全域覆盖；原局部 pair 支持、
combined trace 准入与最终纵向投影证明仍逐对完整核验，不重复计算未被当前条件消费的全域布尔值。
同次 Cross 配对只为原输入 binding 按需准备各原始 domain group 的完整覆盖布尔值，同一 binding 至多
排序一次 trace、检查一次各域。准备绑定原对象和完整域，最多保留输入 binding 数乘域组数的布尔值；
随本次配对返回释放。共享／合并 trace、相反侧支持、H、方向与最终权限仍按 pair 独立核验，不复用
其它成员的覆盖，不缓存配对结果。
两视图的实际 fit 与单侧推导次数相加，受原 4096 总上限约束；配对枚举只计一次。展示位置至多保留一份
含条件 binding 的 Cross fit，不追加 phase 搜索、source H 校准或像素查询。
`CrossFitCompetition.fit_groups` 和 `conditional_fit_groups` 分别保留两权限视图在离散选择前生成的
全部 binding 分组，包括没有完整独立空间支持的组。每个 `CrossFitGroup` 保留原 fit 和该次求解的
独立支持结果；该结果不替代 family、aspect-ratio、完整搜索、最终预算或输出权限。未进入分组阶段时
集合为空，不能把空集合解释为搜索已完整。Best/runner/conditional 仅承担原有展示与单解选择职责，
不得把展示数量当作合法解释总数。两集合数量合计不超过 receipt 的实际 fit 次数；超界结果不发布搜索
前缀。分组记录复用现有 fit，不重做拟合或配对，支持身份索引与保留开销为分组数的线性上界。
当前报告逐组核验原始 binding、物理范围、纵向 domain 及支持状态；缺字段、重复身份、无覆盖却宣称
有独立支持或超界仍保留部分集合均拒绝。该保留机制不宣称上游解释已穷尽，也不自动批准共同输出。

Raster trace 不连续不等于物理边界不同；完整并集重拟合能够成立时，跨 domain fragment 仍可属于同一条线。
坐标邻近、方向相似、support 更多或 residual 更小都不能选择性丢弃组员。每侧原 registered run 数为 R 时，
两阶段 family 相容域计算合计不超过 `2R(R+1)`，以 `family_compatibility_evaluation_count` 保留真实次数；
初次 run、canonical 分组、有条件分组及新增归属解释的稳健拟合尝试预算为 `3R`，完整物理约束拟合
预算为 `2R`。全图同规格测线按合计预检，逐照片采用各自的侧别账本。原有缺边精修至多再增加 `R`。
归属搜索另记实际访问、raw union 输入与 identity 检查、物理域与 raw interval、裁剪与顶点检查、
可行集合及极大性检查次数。每个搜索节点的 required 已由 anchor 或父节点完整 union 证明可行，
pending 中的每个原子也已分别与该 required 的完整原始 union 一起核验。因此 pending 至多一个时，
whole-union 直接复用这份相同集合证明，以 `union_lookahead_reuse_count` 单独记账，不再消耗实际
oracle 访问；两个及以上 pending 仍完整求交，不能用两两相容代替联合域。Excluded 的极大性扩展仍
逐项查询，只有相同完整 mask 的已完成布尔结果才能复用。每条 lane 继续使用原 raw、成员、权限与
4096 次实际核验上限。
令一次 scope 有 A 个原子、T 个原始 transition、Q 条 query trace、V 次实际访问、N 个搜索节点：
原子输入访问不超过 `AV`，raw union 输入不超过 `ATV`，identity 检查不超过 `TV`；每个无身份冲突集合至多 Q 条约束，
裁剪至多 `2Q` 次、顶点检查至多 `4Q²+10Q` 次，极大性检查至多 `AN`。临时 DFS 深度至多 A，
递归节点、分支及最大深度分别记账；节点不超过 `2 × 分支 + 1 <= 2V+1`，实际及复用的分支过滤合计
不超过 `A × 分支`。失败 whole-union 不读缓存，故每个实际分支仍消耗一次原实际核验。
令 B 为分支数，全部 lookup 为 L，则 `L <= 1+A+AB+N+AN <= (3A+2)V+2A+2`。
布尔结果与用途两套复用计数之和须一致；无身份前置时，完整 scope 的 `L=V+reuse`，耗尽至多多一次未完成查询。
启用身份前置时，令其三类拒绝合计为 C，则完整 scope 为 `L=V+reuse+C`，耗尽恰多一次未完成查询；
前述 L、B、N 上界保持。全部前置尝试 F 包括拒绝、三类实际核验和最后至多一次前置通过后 V 耗尽的查询。
完整 scope 的极大性访问等于实际扩展、memo 复用及身份拒绝之和；耗尽至多多一次未完成扩展。
新增工作独立记录全部角色输入 M、原子输入 A、逐原子原始引用 D 及去重引用、索引构建、固定词的
copy／OR／popcount 访问。令 Hmask 为每次选原子时实际 mask limb 跨度之和，X 为所选原子访问数，
变量 mask 的符号运算、临时量和控制工作按 `32(Hmask+X)` 的保守逻辑 limb 上界计费；它不是 CPU 指令数。
该上界与固定词实际访问分别保存并求和，不能把一个稀疏高位当成一个常量成本。
每个 mask 逐次累计 X 和 Hmask。每次选取完整遍历原峰和测线两套定长数组，按 X 乘两者总词数
一次登记实际 OR 次数，含零词。短轴分组只在同一连通分量、同一原测量和当前容差内复用原峰约束，
最多保留该分量不同原峰数个区间。各组合仍独立检查重复测线，按原顺序裁剪联合可行域。

缓存最多 V 项，其字节上界 `Cmemo(E)=256+E×(192+8×ceil(A/30))`，E 为峰值项数；首次实际核验前
仍按剩余额度预检原 memo 不超过固定 32 MiB allowance。身份索引是同一池中的可选加速：同时存活的
完整工作量、索引、memo 和此前 scope 的返回结构预留不能容纳时，明确记录
`memory_allowance_exceeded`，继续原完整核验路径，不建立新物理 fallback 或额外资源池。
令 S 为 scope 的不同 trace 数、H 为 anchor 数、Z 为 `ceil(T/30)+ceil(S/30)`，T 为 scope raw 数，
Rprefix 为此前 scope 返回结构字节上界。输入映射及集合预留为
`P=8192+128M+256A+64D+64(T+S)`；有 anchor 时另计挂起 DFS 的 `64A²+4096A` 与完整物理 oracle
的 `8192+128T+1024S+64A`，三者之和为 Pbase。无 anchor 时只计 P 和此前返回结构。
同一 scope 的测线索引在物理求交时按原 S 个位置复用，每处只保留最近一个原峰和它的扩展区间。
同测线不同峰必须重算。原并集、同线冲突、排序、区间访问次数与全部裁剪核验不变，退出时清空索引。
索引保留 I、构建 J 和前置临时 K 分别为 `256+(A-H+1)(256+40Z)`、`512+384T+256S`、
`512+40Z+32ceil(A/30)`。极大集合列表、排序、不可变返回及校验容器共同预留
`Gwork(g)=256+g(256+8A)`（`Gwork(0)=0`）；规划 g 为剩余 V 额度加一，实际 g 为 B+1，尚无节点则为零。
可选加速准入为 `Rprefix+Pbase+Gwork(g)+I+max(J,K+Cmemo(Vremaining)) <= 32 MiB`。
实际 source 峰以实际 B、E 代入；未启用时仍核算 Rprefix、Pbase、Gwork 与 memo。
每个返回 scope 保留 `8192+16A+Σ(96+8|group|)` bytes，原测量与 identity 字符串借用原输入。
Registration 累加此前返回结构，report 从已独立重放的 scope 重新计算前缀，不能信任自报值。
正常、耗尽及异常均显式清空 memo、索引、临时极大集合并断开递归自引用；耗尽不保留成功前缀。
各 scope 顺序执行，包含此前返回结构的峰值进入原 source work receipt；后续新增 union 计划与拟合
仍由 registration 的原资源合同负责，不能用本搜索峰值冒充它们的完整内存证明。
完整 scope 的节点数等于实际 whole-union 访问加证明复用次数；耗尽时最多多一个未完成节点。
当前分支只保存整数 mask 和原子索引，不保留全部可行子集；完整极大解释与预检前 union 计划最多 N 组，获准拟合的唯一 union 数还须
满足 `3R/2R` 预检。
有 trace 冲突时极大集合数量可以指数增长，二维物理参数空间不提供一般多项式枚举保证；4096 是明确
工作上限，不是完整性保证。搜索预算不替代下游 512 observation 和 4096 pair/fit 的实际计数与拒绝合同。
约束拟合对 N 个点裁剪至多 2N 个半平面、保留至多 `V <= 2N+4` 个顶点，每边至多 2N 个导数事件；
计算上界为 `O(N V log N)`、临时存储为 `O(N+V)`。成功与失败均记录实际约束、裁剪、顶点评估、
初始解检查、边、事件生成/访问、候选、loss/gradient 点项、gap 顶点与原始约束复查次数；
registration work 汇总约束拟合次数、边数和事件数，开发校验从去重后的逐组账本复算汇总及有限上界。
相容域裁剪的工作量为 raw 并集规模的平方上界；相容性缓存只保存 observation 索引组合与布尔结果。
同一角色两轮登记共用原峰索引。仅当两条观察均为第一轮原对象、测量和比例完全相同时，第二轮
可沿用两者的联合域相容检查。第一轮同时核验原峰并集是否每条测线只有一个峰；即使联合域非空，
同线不同峰仍不能用于第二轮。重拟合的新观察与多成员组合重新检查。两轮仍逐组合登记相容性次数。
原观察数 R 不超过单角色登记上限时，按对象身份建立 R 项索引，另用 `R(R−1)/2` 字节记录
未查、条件不相容或条件相容，第二轮结束后释放。不得跨上下边、测量或源文件传递。
Selection 不再
拥有 broader/local containment 或 dominance 逻辑，只消费 registration 的 identity 与显式条件。TOP 与
BOTTOM 是两个独立 registered-run producer，各自使用同一编译合同与每角色 512 条上限；一侧的局部
fragment 不能占用另一侧配额，总工作量只由两侧 receipt 求和。任一侧单独超界即产生
`producer_bound_exceeded`，不能把总数与单侧上限比较、截断候选或静默跳过。Family 完成后，完整 raw 与
registered binding 账本继续保留所有局部假设；同一 registration owner 只按原始两区域条件编译唯一
solver 输入，不按背景角色是否获权筛选。全局 solver 的 fitted observation（包括条件线与 coarse pair）仍独立受
512 条上限约束，compatible pair / evaluated fit 各受 4096 上限约束；局部假设不能占用全局边界配额。
每角色 producer 原始数量不因投影减少；精修完整保留新增测量，由全局 typed bound 拒绝真实超界，
不回填旧数组或隐藏工作量。Registration work 另存原拟合尝试、最终 raw 数与局部假设数；独立线数量
由 raw 减局部数复算，solver 总数另计真实 coarse pair。整个过程不新增
TIFF 读取或 selected-placement query。每角色 run 数、上限、Family state、成员/transition/final identity
与 typed failure 写入 development report 和 Debug。
Normal report 同时保留 best Cross 每条 direct binding 的原始独立区域数；每条 solver 边都必须满足
原始两区域要求，不能以 pair 或 selected-domain 的聚合数替代。Development 校验从原 query 和 transition
复算 raw/binding 区域数及角色权限，再绑定 best、runner 与各 placement；额外 coarse enclosing binding
只可回链同源 enclosing track，始终不取得 aperture 角色权限。

直接 top/bottom pair 有两种互斥的 typed support mode：

| 直接观察 | `pair_support_mode` | pair authority |
|---|---|---|
| 两侧共享足够的 direct trace | `shared_traces` | 按共享 trace 的独立区域与 selected-domain 合同判断 |
| 共享 trace 不足，但两侧都为 role-authorized `direct`、各有至少 2 个独立区域、两侧 trace 并集覆盖每个 selected domain，并且 fixed H 与方向相容 | `complementary_domains` | 并集拥有 template-wide pair support；共享 trace 仍如实记录为 0 |
| domain 并集不完整、任一侧只是 template-local/inferred、支持不足或方向冲突 | 无 | typed failure，保持 review |
| 存在多个非等价完整 pair | 各自保留 | `non_equivalent_fits`，保持 winner/runner 与 review |
| 一个完整 pair 的某侧，与同一个 opposite 还能形成严格更外侧、但未取得全局 pair authority 的直接局部闭环 | 不授予该完整 pair 最终权限 | `outward_role_counterevidence`，保持 review |

`shared_traces` 仍须共享 direct trace 覆盖至少 3 个 selected frame domain，或其中一侧覆盖全部 selected
domain 且共享 trace 仍覆盖至少 2 个 domain。`complementary_domains` 不能借一条 template-wide side 把只在
一个局部 domain 出现的 opposite 外推成全局闭环；每侧的独立区域和完整 union 都必须由已登记 direct
trace 证明。若更外侧 pair 也拥有完整全局 authority，则两者都是离散 placement，继续以
`non_equivalent_fits` review；不能借“更外侧更安全”消除合法 runner。严格外侧反证只比较不相交的 full
interval，并按共享 opposite identity 建立，不使用距离、support 或 residual score。两种 mode 使用同一
fixed-H placement、相同 4096 pair 上界和同一 Gate，不建立第二套 detector；反证索引只作 O(pair count)
的有界归约。

一条短局部线不能外推整条片带。两个不同合法 side tracks 是两个 placements；不按梯度、support
数量或 residual 的未经校准标量硬选。只有 direct top+bottom 同时通过既有 H、原生方向、独立区域和
完整 template-domain pair 纵向资格时，才不再执行“缺失 opposite”的局部精修；单域局部闭环不能取消
整源补边作用域或让原会生成的全域竞争消失。补边预检与正式配对复用同一 direct-pair 求解。
上下边均为无条件、未经局部作用域限定的直接整片连续边，且粗测已取得整片方向时，两侧拟合方向
须各自与整片实测方向范围相交。剔除已证实落在片基上的测线后，共同测线还须在两侧测线联合跨度中
覆盖至少两个独立区域。此时局部斜率区间互不相交本身不触发补边。短线、局部读区及缺少整片方向时
沿用原方向闭合要求。方向不决定输出旋转。普通报告和历史成员各自从原粗测重放补边作用域。
同一批原始过渡的重复拟合不能成为第二个裁切位置。

Direct top+bottom 的局部方向只验证两侧能否属于同一 fixed-H aperture，并计算逐 trace outward
departure；它不会产生 placement angle。任何 binding 的短轴 offset 投影都必须落在该 binding 的
直接 trace span 内，未覆盖的 frame 不沿 fit direction 外推。`ENCLOSING_SUPPORT_PAIR` 可以保留
自己直接观测的 same-state slope，但这仍不是 placement 或 deskew authority。

Domain-complete 单侧 anchor 仍必须有完整方向、明确 role authority，并由同一个 direct binding
在每个 selected frame domain 中分别命中 direct trace；selected domain 少于 3 个、缺少一个
domain、把两个不连通 fragments 合计覆盖、role 未授权或方向不完整时，不能拼接或推导 placement，
继续 review。Holder short-axis center 只在 measurement compiler 中生成有界 corridor；观察登记完成后，
它不再是 compatibility、selection 或边界 authority。Opposite 只由 fixed H 推导，局部 departure 继续
进入 selected placement 的 output budget。

Source-spanning 单侧 direct anchor 与局部 opposite 即使偶然 fixed-H 相容，也不能把局部坐标或方向外推到
整条 template。Opposite 自己覆盖全部 selected domain，或两侧已经按上述 `shared_traces` 原合同独立
闭合 pair 支撑与纵向投影权限时，保留两侧 native height；仅因某侧新增 source-spanning 连续性，不能
撤销已成立的共享 pair 权限。其它局部 closure 仍由 source-spanning side 与有界 H 推导 opposite，
不能把单域共享、互补域分支或更多片段伪装成已闭合的共享 pair。多个合法 pair 继续参与原有竞争，
不按支持数选择，不扩大共同方向或绕过外侧反证。
候选选择、严格外侧反证索引和最终 direct pair 授权消费同一份 pair proof：被 source-spanning 合同
排除的局部互补 closure 仍是反证；拥有完整权限的 source-spanning pair 则是合法竞争方案，不能被误当
局部反证而只保留最外侧方案。

#### Cross 纵向投影权限

`template_cross_longitudinal.py` 是 `CrossLongitudinalProjectionAuthority` 的唯一 owner。Cross line 的
局部拟合成立，只证明它在已观测长轴位置附近是合法短轴边；若要把该 line 用于全部 Frame，必须另行证明
纵向投影范围。该权限只决定 resolved Cross 能否进入 candidate，不删除 Review proposal，也不改变局部
observation、fixed H、runner 或最终 Gate：

| 已登记的直接纵向事实 | authority |
|---|---|
| 同一物理 line 连续 source-spanning | `supported / source_spanning_continuous` |
| direct trace 覆盖每个 selected Frame domain | `supported / complete_template_domains` |
| 至少覆盖 3 个独立 selected domain，且同时包含首、末 domain | `supported / bracketed_template_extent` |
| template domain 未编译 | `unavailable / template_domains_unavailable` |
| 独立 domain 少于要求 | `unavailable / independent_domain_support_unavailable` |
| 有局部支持但没有同时括住首、末 domain | `unavailable / template_extent_unbracketed` |
| 单侧 H 推导没有覆盖每个 selected domain | `unavailable / complete_template_domain_support_unavailable` |

`shared_traces` pair 只有在共享 trace 覆盖至少 3 个 selected domain，或共享 trace 覆盖至少 2 个 domain
且其中一侧自己覆盖全部 selected domain 时，才能把两侧的其它 direct trace 合并用于完整 extent 判断。
仅在两个相同局部 domain 共享、再由 TOP/BOTTOM 各自补齐不同尾部的 pair 不能取得完整投影权限；否则两个
局部 line 会用彼此不共同支持的尾部自证整条 template。`complementary_domains` 仍须两侧各自拥有至少两个
独立区域，并由两侧 direct trace 的完整并集逐 domain 覆盖 template。

纵向 resolved 编译一组 Frame domain；phase 或 topology 歧义且 primary/runner 均存在时，分别编译两组。
每组保持用户 count 指定的 N 个有序区间，并独立执行已有 Overlap midpoint 支撑分割；任一组无法编译时，
不能静默丢弃该候选后授权另一组。其它 unresolved 状态不产生 domain 权限。

同一 Cross fit 必须分别满足每组原有的完整覆盖、独立域数量与首尾 bracket 条件。共享 trace 的
“3 域，或 2 域且一侧完整”表达式逐组成立后才允许合并其它 direct trace；每组可以由不同的合法分支成立。
单侧 anchor 的完整覆盖例外要求同一个 binding 覆盖所有组。两个候选不是额外独立证据：不得把两组
合计为 2N 个域，不合并候选几何，也不对覆盖序号取并集或交集代替逐组判断。连续 group 的域支持数取
各组最小值，与原始空间支持数仍按原合同归约。Cross 登记和 refit 仍只执行一次，不因候选数增加查询、
拟合或 pair 上限；对已有 trace 的域判断最多两组，不改变纵向候选顺序、歧义或 Gate。

Normal report 与 Debug 必须显示 state、basis、逐候选已覆盖/总 domain、联合首尾 bracket 和 typed failure。
Authority 同时保留每组实际区间与覆盖序号，其 identity 绑定分组区间；序号完整不能代替几何身份。
Normal 校验要求非空域组数量与 phase 状态对应；development 校验经同一纯 canonical-support owner，
从 retained SequenceFit 的 native/inferred 坐标、共同 W 与 Overlap 事实重建域并逐组核对，不能成对删组
或更改区间。此检查不测量、拟合或建立新几何路径。
以上判断只消费已经登记的 trace/domain，不新增 TIFF query、候选、score 或 selected-placement requery。
域覆盖查询在同次调用内建立有序有限 trace 视图，以二分查找核验每个原闭区间的 `0.5 px` 包含条件，
避免为每份上下边组合逐域扫描全部 trace；逐候选域、覆盖序号、pair／fit 上限与权限判据保持。
临时视图仅保留既有 T 个坐标，调用结束即释放，不建立跨成员缓存。

照片长轴归属已经 resolved、短轴仍为完整直接 aperture 竞争时，
`template_common_output.complete_cross_height_calibration` 可建立 `CompleteCrossHeightCalibration`。
它复用共同 H 的完整成员 owner：两份权限视图全部成员、完整 membership 投影和已闭合的局部精修，
每个成员都须有直接双侧角色、完整物理方向／H 与独立空间／纵向支持，且逐成员比例检查不阻断。
单侧推导、support 用途、未完成搜索、未覆盖成员或单份条件提案均不能取得这项校准。

该证明将全部成员自己的直接 `height_compatibility_px` 取保守 hull，再与原 source H 状态相交；W 状态
保持。Hull 表示互斥解释的 OR 包络，不将各成员 H 求交、不声称其观察同时成立，也不增加独立 rank。
原成员区间可以不相交；`JointAxisGeometry.canonical_state()` 仍只产生整源固定输出尺寸的确定性代表，
代表可以位于离散区间之间，不能成为照片高度观察或新的成员几何。证明保存初始／校准 source identity、
全部 observation pair、各自 H、两视图精确映射与实际成员 H 评价次数，后者等于成员数且不超过
`MAX_CROSS_PAIRS`。归约与来源去重只访问原有有界账本，不新增像素、拟合、候选或 LP。

校准严格发生在原 Cross 求解之后、placement 组成和预算之前。原始 `cross_input`、两份 fit view、
每个成员的 native H、方向、raw 支撑和全部联合可行状态保持，不以新 H 重跑精修、配对、比例或选择。
新 source identity 随全部 placement 重建；原生边界、联合状态与 mandatory 不变，固定尺寸与对应预算
重新生成。H hull 扩大不保证确定性尺寸代表或固定窗口扩大；新增较低 H 的解释可能降低代表。
预算失败不能反向修改 hull、尺寸代表或成员集合。只有正式 canonical context 使用该证明，历史 phase
成员继续从自身初始 H 独立建立上下文。
此项校准不授予 selection：成员自己的 aperture domain、enclosing 竞争、内容、范围与共同窗口预算仍由
原 `CommonHOutputAuthority → CandidateGate → DecisionGate` 核验，任一缺口仍阻止 TIFF 输出。
普通报告校验初始设计 H、整源尺寸与共同成员映射；开发报告从原 Cross 输入重放完整集合，拒绝删成员、
改 H、删证明或把校准结果回填为原始输入。它与跨 phase 的 `CommonSourceSizeProof` 是不同证明，
不替代后者的同一独立原生 W／H 证据要求。

逐照片 Cross 的 `NativePhotoFrameHeightCalibration` 在各照片完整解释集冻结后建立。只有完整直接
TOP／BOTTOM、正确外侧角色、三区域及贯通连续性的成员可以提供高度；其它成员仍完整保留为输出义务。
高度在整张原生照片的完整长轴范围内按同一 trace 比较 TOP／BOTTOM，避免把左端上边与右端下边相减而
重复混入共同倾斜。连续线族的高度极值由范围两端包住，双方全部域内 raw trace 另作为事件逐项保护；
位置／完整方向边际、原始及有效联合域都保留，不假设两边同斜率。Cross 采用自身的 `+tan(angle)` 约定，
不能复用 Sequence 的负号；部分长轴边的 Cross anchor 投影采用同一约定。全部合格
donor 的高度取 OR hull，再与原 source H 相交，多照片至少需要两个不同 donor Frame。该集合只有覆盖
整条源图实际 count 时才能改变统一尺寸；单 lane 不能借局部高度改变多 lane 源图。
原 H 已含观察时不再追加此校准，新 H 仅用于固定输出尺寸，不回填原 Cross input 或重跑竞争。
校准的 `member_height_protection_intervals_px` 按原 scope／成员顺序保存完整必要相容范围。直接 aperture
边对在该成员自己的同一 reference 比较上下边：保留完整边际、原始／有效 joint 的参考坐标投影及该处
原生 raw，不能仅用原 `height_compatibility_px` 的较窄登记范围取消已保存 joint 允许的状态。原登记字段
与全部成员保持；单侧及 enclosing 仍使用自身原模型范围，不产生新的双侧高度观察。
保护范围缺失或与观测 H 不相交仍拒绝；相交仅表示未在这一必要条件中冲突，不证明双侧同状态可行、
新增 donor 或输出资格，也不筛掉任何竞争。报告从同一原生父证据重放完整有序区间，拒绝删项、替换或
缩窄保护；最终共同窗口继续逐成员核验全部物理需求和固定预算。

逐照片完整集合含 `ENCLOSING_SUPPORT_PAIR` 时，不用局部直接 H 改写全部成员的物理 source H。
`NativePhotoFrameOutputSizeProof` 只确定共同输出尺寸：从全部逐照片结果中取已唯一 resolved、仅有一份
完整直接 aperture 解释、且没有任何 enclosing 竞争的照片。每对边须有自身 scope、完整原生联合域、
三区域及贯通连续性、无 conditional family，原始 raw 必须由该登记独立拥有；多格至少两张不同照片，
所有符合条件的 donor 都须保留。每个 donor 在原 fit reference 比较 TOP／BOTTOM 的完整边际、
原始／有效联合域和该处 raw；全部高度取 OR hull，与原初始 H 仅组成独立的 sizing source，尺寸代表
仍由原轴顶点重心 owner 产生。选择 donor、reference、hull 和代表均早于窗口及预算，不试探有利尺寸。
该 sizing source 只供固定尺寸 owner 使用，不进入任一 placement、Cross、比例、原生相容检查或 partial
role 的 H 准入。所有成员继续使用完全原 source W/H、方向、joint 与 raw，包括不与 donor H 相交的
解释；它们必须逐一进入完整 mandatory OR 和新的公共窗口预算，不能当作物理反证排除。
原 H 已有观察、多 lane 未覆盖整源 count 或独立 donor 不足时不产生该尺寸证明。完整父集合、全部
donor 来源、尺寸及实际测量费用由报告重新构造；删除未改变 hull 极值的 donor 也不能通过完整父核验。

原整源提案预算未通过时，`NativeSourceOutputSizeProof` 也可从同一完整登记账本中提取上述独立 donor，
仅为原整源 placement 生成一份 `SourceNativeSizeReview`。至少两张不同照片、全部合格 donor 的 OR hull、
同一 source／Sequence／scope 与固定尺寸 owner 保持；单张源图只需一份 donor。未闭合的照片及全部
原失败仍由 `photo_frame_cross_attempt` 独占，不把局部成功解释成完整集合闭合。新方案使用原 placement
每个 slot 的完整物理 envelope、mandatory 保护和原 W/H；只改变统一输出窗口尺寸，逐 slot 重算原预算。
独立尺寸不能排除其它历史解释、收窄物理 source H 或补授边界角色、照片序号与自动批准权限。

该阶段在 selection／Gate 之后执行，与 `common_h_output` 分别保留；前者只改变一个原 placement 的
输出尺寸，后者证明完整竞争集合，两者不能互相替代。原四份 canonical、三十份 phase Review 和一份
完整共同方案的总保留上限仍为三十五。尺寸 recipe 仅借未占用位置，不驱逐任何原提案；没有共同方案时，
原第三十五位置仍可使用。有共同方案且三十五位置已满时，只保留未启动的 bound 诊断和身份扫描费用，
不生成第三十六条 retained label。`SourceNativeSizePlan` 保存原占用数与有界身份扫描费用；
计数包括失败但已有 ID 的 canonical 提案和全部 phase Review 尝试，不数共同方案内部成员。
三十份 phase Review 的原分类与容量保持。它不新增像素查询、Cross／phase fit 或 LP。先按全部已有原生测点、scope
与完整 mandatory 顶点预留测量及窗口工作，沿用 `128N` source-value 和 `10N+32 MiB` 临时量上限，
其中 `N` 为实际源图像素数；原测量访问、已启动 Frame H／尺寸／部分角色测量访问、原阶段峰值和仍
保留的共同方案与 phase Review 一并计入，未准入不启动。后置完整历史资格另预留仍活的 Frame batch
与已准入输出计划的保留量；历史峰不代替同时存活量。
已启动失败保留全部 donor、失败事实和费用，预算失败的完整窗口仍可用于人工检查。
普通报告重放全部 donor、原物理保护、尺寸、窗口、预算、失败及计划；开发报告进一步把 prior 工作
绑定原不可变阶段 receipt，并复用已核验的逐照片集合，避免重复求解。新派生编号只允许双射重命名，
原 source、边界、scope、parent 与 native footprint 标识保持。Debug 单独标记人工方案，不进入最终输出。

完整共同方案已取得成员资格、但共同窗口预算失败时，可另存 `NativeMemberReviewPortfolio`，引用其中
已经保存的完整原生输出。每个成员实际 footprint 的 `(lane_id, lane_ordinal)` 集合必须精确覆盖整源
全部 requested slots；局部照片的 `FormatPlacement.output_slot_count` 不能代替此检查，不能平移或重复
一个局部窗口补齐其它照片。已占用 canonical、phase 或尺寸 Review 身份的成员不重复保留；其余完整
成员先按原 Common 顺序冻结，再逐份核验自身窗口预算，失败预算也保留。只借全部旧项之后的空位，
所有新成员合计超过原三十五份总量时整批拒绝，不按预算、黄金或排名取成功前缀。原完整 Common、
全部竞争和失败保持；此记录位于原 Gate 与尺寸 Review 之后，不成为 selection 或 TIFF 输出依据。
编排直接把已完成的 phase／尺寸 Review 父项交给同一构造 owner，不为传递它们额外构造一次完整
lane。最终不可变 lane 仍重建并核验全部父项、容量、原费用与所保留引用，selection 和 Gate 保持原值。

新记录仅保存原父 ID、成员索引、逐 slot 原 footprint 索引／ID 及自身预算，几何由原 Common 独占。
不读取像素，不新增 fit、projection、尺寸或窗口求解。令 M、F、U 分别为原成员数、完整 requested slot
数及已存 native footprint 数，V 为这些 footprint 的 mandatory／requested／required／canonical 顶点总数，
I 为所访问 placement、lane、geometry 及旧占用标识的字符总数，K 为旧 retained root 占用数。先从原
Common work 的 `member_budget_evaluation_bound` 取得完整 U，复用过的输出也不漏计。原 Common 构造
同时冻结自身预算是否通过及原 native 存储界两个标量，并由 typed 回读重算，后置准入不为适用性或存储
检查重新遍历成员。长度预检先预留
`4096+128(M+F+U+K)` 次访问及 `8192+256(M+F+U+K)` bytes；不足时不遍历成员或构造旧 ID 集，
新增访问为零。已开始的长度遍历即使后续拒绝也保留费用与实际峰值。完整身份扫描再预留
`16I` 次访问；自身预算及构造、runtime 核验和两次外部重放合计预留
`4[4096U+256(V+U)max(1,bit_length(V+1))]` 次访问。引用／预算保留量为
`4096+2048(M+U)+4I` bytes，峰值另加 `8192+256(M+F+U+K)+64V` bytes。原测量、已启动 Frame
测量、global sizing 与 source sizing 的独立增量费用及仍存活父项一起进入原 `128N`／`10N+32 MiB`
总池；不重复累加各旧 plan 的 prior。后置完整历史资格继续预留新引用的存活量。普通报告按原父重建
完整引用和自身预算，开发报告再绑定不可变阶段费用；不借共同窗口的 member budget 作为自身预算。

已有完整全局共同成员资格、但共同窗口预算失败时，`GlobalCommonSizeRecovery` 可在同一原生测量与剩余
登记／membership／Cross 上限内补建逐照片测量。局部集合仍可未闭合，只有已唯一闭合的独立 aperture
边对可以提供尺寸；其它局部解释和失败全部保留，不能替代或排除原全局成员。`NativeCommonOutputSizeProof`
把尺寸绑定原共同 ID、完整有序成员、同一 source／Sequence 和全部 donor；原全局物理 W/H、source authority、
group 映射、每个 native footprint 与 mandatory 均不变。只重建统一窗口及逐成员预算，尺寸在检查窗口前确定。
所有成员仍经过原资格、内容、source／候选／decision Gate，局部测量不增加物理成员或自动准入权限。

该恢复位于既有内容检查和 selection／Gate 之前，不另选 placement，不增加像素读取或 placement LP。
独立 phase Review 在此分支提前生成并缓存一次，只为预留其实际存活内存；不能进入选择。旧全局共同方案
的完整存储先预留，Frame collector 使用当前前置活集上界；已保留的早期 Frame 登记由 collector 自己计一次。
阶段返回后，候选结果继续按原 retained bound 保留，已释放的 solver scratch 只参与该阶段历史峰值，不再
与后续尺寸 scratch 同时相加。尺寸元数据和全部窗口仍用原 `128N`、`10N+32 MiB` 检查，失败保留原方案
及完整费用。普通报告重放原共同方案、测量、尺寸和全部窗口；开发报告在原输入／实际存活量下重放一次
collector，随后复用冻结结果重放尺寸，不能把仅测量完整误当逐照片输出资格闭合。

部分高度长轴边的 aperture containment 仍消费完整原角色 fact。逐照片直接双侧 aperture 先运行原
owner；原拒绝保持。原证明通过后，还须核验同 scope、直接角色、三区域、连续支撑与完整 native joint。
长轴位置保留原 Sequence binding 和 native 完整区间的 hull，沿完整 fact trace 跨度及两端半像素投影
原始／连接联合域；TOP／BOTTOM 分别在所得 X 域投影自身完整位置／方向、原始／有效联合域和全部域内
raw。保证的内部范围与原 aperture 域取交，只能收紧；越界、塌缩或缺证继续拒绝。原角色位置字段、
Cross 来源和 basis 保持，不修改全局 owner 或 enclosing-support 路径。
单侧 Cross 另须该照片的完整独立直接 anchor，以及至少两张其它 donor Frame 的上述原生 H 证明。
它同样保留原角色完整范围与原生完整投影，用 anchor 和独立 H 的全部状态检查包含，basis 为
`INDEPENDENT_NATIVE_FRAME_HEIGHT`。格式 H、同照片循环校准和有利 trace 子集均不能代替此证明；
该项不增加 rank、终端或照片序号权限。

逐照片 Cross 仅当 phase 已闭合、照片 START／END 独立取得坐标资格、原完整成员搜索只剩
`member_authority_unavailable` 时，追加原生边框反证。对一侧原 query，用全部已获权、无条件、三区域和
贯通的同照片 TOP 或 BOTTOM 线，以原 raw 极性区分相向的两组。所有内外 joint 顶点及原峰完整区间
共同界定可测域。暗条必须四连通地穿过三个区域的严格双原峰核心，外部亮材料必须以另一组件连到
真实 TIFF 外缘。量测使用原生 Rec.709 亮度，核心与照片侧、外侧的对比超过局部波动和一个量化级。

照片侧的反证使用同一二维内容测量合同，在原竞争组的 raw 位置测量连续栅格。栅格限于共同内部和
已接通的材料跨度，其每个完整单元都在所有内侧物理域之前，连续覆盖原峰完整区间及两侧各一个内容
采样深度。原可测角度和半像素加入保守包络。每个单元须有两独立方向的纹理，三种 trace 对齐与两种
normal 相位使用原物理单元尺度，任一完整列的连续证据可反驳该 raw 充当本照片边界。材料、原峰、完整
纹理列或范围缺证时维持原结论。

`native_photo_material_membership.py` 记录原照片、角色、家族、完整原成员和 raw 并集。反证只结清同一
未锚定原组的投影要求，全部原组及 solver 代表仍登记。若任何被反驳代表出现在保留 Cross fit 中，整张照片
沿用原缺口。输出使用原 fit、原自动准入和完整保护规则。材料读的像素预留为矩形面积的 96 倍值访问、
64 倍临时字节，纹理列分别按各窗同倍率计费，另计顶点、原始成员与测线元数据。所有已启动读取及保留量
共享原 Frame source 工作池。普通报告复核原基线、双走廊、连接掩码、纹理单元和原成员账本。开发报告以
原注册阶段重建整个 Frame，再重放追加证明。

`native_scoped_photo_texture.py` 也可在独立长边和独立源宽度确立的共同照片内部核验短边。原弱边的
完整区间继续约束内部读区。真实载片响应给出短轴的读取外限，相邻原材料边对提供同源片基颜色。
完整原峰的所有像素须由同一非片基组件跨过，接回原内容登记的一整个单元。局部窗口的同一组件须
同时到达两侧，且所有单元分别通过原二维纹理门槛。作用域内的原组、原边、拟合和搜索账本完整保留。
每份使用受反证原边的几何解释保留记录，解除该解释的共同窗口义务。其余解释各自完成尺寸、位置、预算
和保护。此证明只授予所测局部反证。报告保存原峰、见证 RGB、原内容单元和连通掩码，复算纹理及
掩码连通，开发报告重放原几何和完整工作顺序。

若没有可规划的载片外限，且同一照片的两条长边各自具有原生坐标资格，允许在两边完整物理域之间
复核尚缺锚点的短边组。格网作用域同样须具备这两条实测长边。只读取尚未被正式、条件或外框成员
用于拟合的原峰，不授予原边反证。沿用三种切向对齐，在原走廊内枚举一个物理单元的全部整数法向
起点。每个单元的双向纹理、完整峰及局部四连通穿越均须成立。穿越组件还须在核外两侧各包含一个
完整、身份不同的原图内容单元，保留斜率保护。颜色分类只读各纹理窗横向外扩两个内容采样深度的
并集，空隙不可连接。预检按所有纹理窗、完整掩码、实际分类像素与全部片基色面核算，包含未命中的窗。
黄金验证用原 TIFF 重建片基供样、纹理、两侧内容单元和原始组反证。

`native_photo_exterior_front.py` 对已闭合相位、无正式 AP 组的原逐照片外框竞争追加短边读数。每侧限定在
该照片已确认的共同内部，复用该侧全部原生测线和完整峰区间。读取从真实 TIFF 外缘一直到另一侧走廊之前的
原内容单元。使用外侧和内侧各行的三通道中位数确认统一方向与原始 RGB 量化间隔。前沿两侧须分别连通
真实 TIFF 外缘和同一照片主体。前沿须落入每个原峰的完整区间，照片主体须包含三个原区域的完整占用单元。

其它同侧原边只有在其完整原峰与测量核都位于已证实外部时才能被排除。与测量边界相接或达到测量核尺寸的
组件保留为可能片材。双方实测前沿须与唯一保留外框的两条有权原边完全相同。该外框沿用原 membership、
方向、投影、固定窗口、内容和余量核验。原始竞争全集及反证继续记录，前沿只用于核实原外框的归属。

`native_photo_exterior_stage.py` 先为原测量和原内容单元索引预留工作。每次读取再按实际矩形面积的 256 倍
预留源值访问，同时为原测线中位数、组件和反证留出空间。临时存储按面积的 128 倍加报表保留量与仍存活的
父证据共同准入。已启动但缺少物理证明的读取同样保存全部原 RGB 行统计及可用的分类位图。普通报告复核原
短轴登记、读取顺序、正负读数、组件与完整竞争账本。开发报告还用独立保存的原测量和占用单元重放阶段准入。

`native_stock_front_stage.py` 针对相位已闭合、完整短轴解释已经具备独立资格，但共同窗口宽度不足的照片
追加原图测量。宽度预检沿用同一固定裁切窗口及原保护多边形。片基颜色取自同一片条中最近的、已独立登记
的原暗色分隔带，由两条原边在三个原测量区域共同限定。预检只调度读取，实际反证只使用已登记原峰、
原内容单元和原 RGB。

`native_photo_stock_front.py` 在照片共同内部读原峰完整区间及对比所需的两侧取样。某条外侧短边须同时
通过双尺度三通道对比及全部原测线，并分别接到同一个暗片基组件和同一个照片组件。照片组件须完整容纳
三个原区域的登记内容单元。只有全部原峰位置都被该照片组件覆盖、每条原测线上均位于已实测外侧前沿
以内，且至少一个登记内容单元完整超出该竞争边的联合位置范围时，才可解除该原边对应解释的共同窗口
义务。全部原始成员和原峰继续记录，其余成员重新通过尺寸、内容、保护余量和整张安全 Gate。

短边追加读取共用源工作池，亮暗分类、连通、原 RGB 统计和保留账本一并预留。取得首份能改变成员资格的
反证后即重算共同窗口，让剩余预算用于实际保护范围核验。普通报告复算分隔带取样、原峰、连通和反证。
开发详情从原成员重放宽度预检、读取顺序及工作。复核相邻片材时，可将已经由后一格验证的接续作为
前一格的测量起点，每次仍须在实际相邻接缝重新核验同一片材且保留原边界。

`native_exterior_cross_support.py` 可为已闭合相位的逐照片共同窗口补充独立外侧界限。仅当一格的完整
Cross 集合均有直接 TOP、推断 BOTTOM，且原共同窗口预算不足时，核验相邻格的已获权直接 BOTTOM。
候选相邻格的全部解释须共同支持该边。向外保留该边的完整原生范围，至少两个原采样区域的外侧测量
须实测连到同一个连续材料过渡。过渡覆盖本格原完整保护区的长轴范围，保留全部单元的原 RGB 几何、
逐列同向信号、完整物理直线域和直到真实 TIFF 外缘的材料范围。外缘色调由原保护范围之外的测量取得，
仅用于复核已连续的过渡。分区色调一致后，逐原像素记录超出邻近外缘材质原 RGB 范围及一个测量
量化级的点。八邻域连通的偏离保留原保护结果，孤立点保留在原材料测量账本。竞争、断点或预算不足时
同样保留原结果。

没有可读的相邻 BOTTOM，且居间一格的全部解释同样只有直接 TOP 时，可以从隔一格的同一获权 BOTTOM
测量外侧接续。供体全部解释须共享该原边，保留原三区域依据和完整联合线族；从原接点直到本格完整保护区，
每列均须保留同一原 RGB 连续过渡的有符号读数。仅供体内侧的响应可伸至读区内缘，靠目标的接点到保护区
须完整测得。目标区向外逐原像素核验直至 TIFF 外缘，将最后一个无法归入外缘色域的像素也纳入保护；
其后完整区域的分区色调仍须与测得外缘一致。报告重放完整范围及其向外前缀，独立边和所有成员原尺寸继续
参加同一固定窗口的余量核验。

完整外侧界限包含全部实测过渡区间及外侧测量核。用各合法测量中最外一侧约束每个保留解释的推断
BOTTOM。保留每份实测 TOP、原 H、原长轴联立极值、照片范围和全部竞争，固定窗仍逐成员核验余量。
第一次输出完成后，追加工作使用原 source pool 的剩余访问额度与实际存活量，保留已开始的全部测量。
每次测量预留矩形面积 128 倍值访问与完整直线域复核的二次项。追加临时内存按原像素掩码、分区量测、
单列单元精测和仍存活的证据分别预留。普通报告从原固定窗口重放测量申请、连接和逐列约束；开发报告
还复核实际追加前的预算和已登记照片。

`native_dark_carrier.py` 可在原相邻外侧测量未启动时，核验较暗扫描背景上的整张片材。仅用于相位已闭合、
共同窗口余量不足、该格全部解释均为同侧直接而对侧推断的 AP 集合。各份直接边须有独立三区连续支持。
在原完整长轴保护宽度逐像素分类，背景取自原保护以外直至 TIFF 边缘的分块 RGB 极值，邻块共用原量化
保护。上下两侧分别沿用所属外缘色域，分界取扫描中线。唯一八连通片材须跨中线并接到每份直接边的
每个原峰。各原峰内须同时有该组件和两种原生测量宽度下三个通道一致向内增亮的接点。对侧响应须在
该组件前沿两个长核以内贯通全部原测线，向两端各多覆盖一块，逐线首段连续响应须支持同一物理直线。
任一原峰、接点、方向或连接缺失时保留原保护。

两侧均保护所有像素数达到原间隔核的连通分量，并额外外扩一个间隔核。原长轴范围、各成员标称画面、
实测边全范围投影和全部原峰区间继续保护。对两侧同时核验，禁止只选有利的一侧。可选的内部接续精测
之前，先按同侧直接的照片原测线跨度预留最小读取额度。实际读取按原保护区向外对齐分块并各加一块，
整幅短轴每像素预留 112 次值访问、32 字节临时空间，另计原峰、分块中位数和方向复核。普通报告重放
原始读区、两侧 RGB 极值、分块中位数、原像素掩码、连通关系与保护范围，黄金验证用原 TIFF 逐项复测。
报告 schema 为 297。

`native_partition_exterior.py` 可在同一来源已独立确认完整片带分区时，为该逐照片窗口实测两侧外部。读区
覆盖原长轴保护范围的全部像素列，并包含与该照片相邻的已证实原分隔接点。两侧实际 TIFF 外缘须与片带两端
和各分隔接点的原 RGB 完全一致。逐列计算从外缘起连续相等的长度，分别使用全列最短值，向外再保留一个原
测量核。首个不同像素及原解释中已有独立测量的全部实际边界继续受保护。该证明只给固定窗口提供外部范围。
每份 Cross 解释、原尺寸和预算均单独核验。报告用完整逐列长度、原接点、读取范围及源工作账本重放。

`native_optical_exterior.py` 在相位已闭合、逐照片共同窗口仍缺余量时，核验颜色会变化的扫描外缘。
同源已确认分隔的连续片基核心提供上下两侧的原生有符号接点、外部 RGB 极值和外缘测量深度。
按既有双尺度核对两道光学过渡，分别从原分隔接点追踪连通分量，连续覆盖全部原照片测线。
片带两端到真实 TIFF 边的完整原像素色域须同时符合实测背景。光学过渡、末端色域和逐列 RGB 读数共用
原输出阶段剩余的访问与内存额度。
至少两张仍需外缘保护、且同一已证分隔可规划双侧光学测量时，先为完整读区保留访问和峰值内存。
逐格测量只能使用余额。逐格核验后按仍需保护的窗口重建光学计划，只计实际启动的工作。
预留本身不形成测量结果，原像素复核和完整窗口预算要求保持不变。
逐列读取限于仍缺余量的照片完整保护宽度。取首个无法归入外缘色域的原像素及原分隔连通接点中更外侧的
界限，再向外保留原测量核。原实测 aperture 和每份解释的完整几何参与共同窗口、内容保护与裁切余量核验。
普通和开发报告重放原分隔、两侧测线位图、连续接点、两端 RGB 极值、逐列前缀、工作账本及实际使用的窗口。

`native_carrier_extent.py` 可为包含 enclosing 解释的同一逐照片窗口补充双侧片材外缘。读取覆盖该格
全部原长轴保护。照片自身的独立原生长边可定位外侧测量，也可用同一已闭合相位的相邻照片原长边。
首末格的另一长边未观测时，内侧独立边可定位单处外侧测量。两侧有符号原 RGB 过渡均须贯通原有
测线并延伸到同一段已位于原长边完整物理域之外的片材。多条过渡须分别连到同一片材和同一外侧区域。
原保护区外及真实 TIFF 外缘的 RGB 范围提供背景。与过渡同一连通分量的原像素、够跨过原测量核
的额外连通部分及完整测量核共同决定可见内容界限。应用界限时保留完整长轴范围和实测 aperture。
仅一侧与全部实际 aperture 相容时可单独使用该侧。早期已付费的同照片测量覆盖全部所需长轴保护时，
复用其原保护界。全部原解释仍参与固定窗核验。测量共用原 source pool，逐项保存计划、连接、
工作预留和应用范围。

双侧读数超出剩余预算时，可在同一原范围内独立核验一侧。从所有保留解释的原照片多边形和完整实测 aperture
投影，计算每侧可能缩减的最多保护范围。优先补测有望消除余量缺口、可准入且可缩减范围最大的一侧。实测仍须
通过完整原测线、照片外锚点、材料连通和 TIFF 外部检查。应用范围仅限该侧，另一侧沿用该成员原保护，固定窗
仍逐成员核验。报告保存实际测量侧，普通和开发报告用同一范围、原方向及工作预留重放。

载片的原采样区域确定局部物理方向。测线之间及测线外的原连续响应须全部连接到同一片材及实际外部锚点。
采样区域之外的弯折仍按完整原像素包络受保护。若同一照片已在上下两侧证明外框、原内容与 TIFF 外部的对应关系，
`native_scoped_carrier_extent.py` 可从原前沿读数延伸到该格完整长轴保护区。追加只读取原前沿附近的外侧范围，
保留原已验证区域的分类摘要和新增完整分类掩码。每列须同时具备连接到真实 TIFF 外缘的外部和连接到原照片主体的
片材。保护计入完整相关片材和可能继续越过测量边界的成分，保留原测量核。任一侧失去连续范围时，该读数保留，
保护仍沿用原结果。普通和开发报告均从原前沿、照片顺序和完整窗口范围重放这份证据。

同一已闭合相位中，前一格已通过双侧外缘核验时，后一格可从前一格面向目标的实测边缘列续测。同一照片序号账本、
真实 TIFF 外缘及两个原颜色分类必须一致。两侧分别保留先前与原照片主体连通的列掩码。续测覆盖接合列、间隔和
目标完整保护区，重叠部分复用已测分类。整段每列都须与原片材主体处于同一连通分量，保护高度从目标区自己的完整
掩码得出。两级报告校验按实测顺序核对先前连通列和全部重叠像素，以及新增窄带的完整读数。接合、连通或预算不足
时保留原保护。追加测量沿用原每像素工作预留和 source pool，各有效位置、原尺寸和全部预算继续核验。
已有同片材续测能解除整格余量缺口时，优先复用已测主体。开始前为可能需要的独立读数预留工作，续测欠缺时
可继续执行原独立测量。
每侧可从实际 TIFF 外缘逐行核验目标全宽的外侧色域。首次出现异色的行作为保守界限，原测量核和每个
异色像素均保留。该路径仍核验整段片材与原主体的连通，省去第二次连通分析和孤立噪点分类。首次处理后，
如果后邻格已有独立上下原前沿，可用剩余额度逆向核验该格。报告按实测顺序重放两种接合方向。

`native_joined_carrier_extent.py` 可在目标格缺少独立外侧测量锚点时，以前一格已验证的普通双侧片材
读数接续。两格须属于同一已闭合序号账本。复用双方重叠的原采样格，在同一原坐标同时核验同向过渡和
对应已测材料的连通像素。新增读区从真实 TIFF 外缘覆盖目标完整长轴范围。前一格实际过渡的最内侧
读数加原材料核限制补测深度，目标仍须在每个实测格找到相连过渡。在已有保护下可能仅需收紧一侧时，
邻格深度只决定先查哪侧。若单侧无法取得合格窗口，在剩余访问量和峰值内存允许时可从同一原接点
独立核验另一侧。每侧至多一次，每次均从目标原保护重建，未采用侧沿用原保护，不能拼接两次单侧结果。
失败读数也按原顺序登记和计费。读区尽头须留下完整原测量核，无法闭合时保持原窗口结果。
已连续实测整段的邻格可把经核验的片材端部作为下一格的实际接点。两侧都需要核验时，可从前一格与
原已测片材相连的三分区原测线取得独立外缘 RGB 范围，也可复用同一实测片材端部已证实的外缘色域。复核到目标
原像素账本中首个显著材料行之前的每一行，要求整行目标宽度与源外缘颜色相容，并使用最先不能证实的行作为
保守界限。保护计入所有显著独立材料和首次出现的不同颜色。报告保存原过渡、接合区与原测线的片材掩码、
新读区的 RGB 极值及其范围；普通和开发报告重放相同源、同一序号、共同接点、全部读数和预算。

已有同格独立双侧片材时，`native_carrier_color_extent.py` 可核验原方向过渡和主体支持下各候选的原色域，
仅采用与所有通过校准的色域均相容的完整外侧行。候选的原测线和已读色域逐项记录，任何显著原片材
继续参与保护。相邻已测过渡可限定首次补测深度，原全深度读数仍有预留；新测量保留完整向内测量核才可使用。

双侧片材界限由同一格原查询及完整保护宽度独立证实后，可限制原 aperture 未测位置的外推。每侧保留原
及生效测线的完整定位区间、实测支撑包络和原参考位置。把完整物理线族限制在实测片材范围后，原参考位置
及所有原测线的投影极值须保持。从相邻格继续取得的双侧原前沿，可同时保护实测片材和超出色域的原 aperture
测线。原几何、W/H、边角色、全部成员和固定窗余量继续独立核验。
外缘追加先扣除上一步已执行的原像素读取和数值工作。逐格原窗口生成后，已完成的同格联立投影给出实际状态数，
可退回未使用的状态预留。相容性核验、原测线与补测的全部已付工作仍计入同一预算。

续测得到的外侧界限只重建原固定窗口、源边饱和与四侧余量。`template_output.py` 复用此前计算的完整状态包络与
测量余量，并按新窗口复核包含关系。密集桥接的原有二进制峰格式保持一致。完整表格校验一次覆盖有限数值、区间、
极性、保留位、按原测线排列和局部定位宽度。获权消费者继续按原测线解码各自读取的峰。

### 8.2 `ENCLOSING_SUPPORT_PAIR`

可以使用一对直接外侧支撑作为完整输出 top/bottom。Pair 的 observation basis
可以是 sharp transition，也可以是第 6.3 节闭合的 broad material；两种 basis 使用同一输出权限和预算，
但不能把多种非等价解释按强弱评分。它必须同时满足：

- 两侧共享相容的 registered spatial support 和局部方向；
- 两侧均 source-spanning，或覆盖 3 个独立支持区域和 `min(3, count)` 个长轴 frame domain；
- 未取得 source-spanning 权限的每一侧，其原始 trace 范围还必须分别包围每组候选的完整长轴 extent；
  只命中末张照片前段或只由两侧并集包围范围，不能取得未观察尾段的直接外框输出权限；
- broad basis 额外要求两侧 outward background、共同 polarity 和唯一 pair；
- 直接 span 完整包含 canonical fixed H；
- `H < support_span <= 1.1H`；
- 完整位于 lane/source authority；
- Pair 身份已经唯一闭合：来自原 direct aperture 竞争的唯一获权 pair，或独立 support 搜索的唯一合法 pair。

两侧 `boundary_use` 必须一致，禁止 aperture/support 混用。原 direct aperture 竞争已通过全部权限、反证、
覆盖与方向检查并唯一闭合后，保留 `APERTURE_PAIR` 及其实测 H；同一对线同时包住 nominal H，不撤销
已经成立的照片边界角色，也不将实测 H 改为支撑框内的名义高度假设。该直接 H 仍须与已支持的 W/H
比例相容，冲突保持 Review；通过后才可按原合同校准 source H。完整 raw 区间、物理线族、局部变化、
固定留边与完整内容包含仍由输出 owner 负责。此顺序由边界权限决定，不比较两种用途的
预算或黄金表现来选较容易通过的一种；不再为已唯一闭合的 pair 重做 enclosing 检查或保留相应用途状态。
不同 ID 的外框不得取代原唯一获权 aperture。背景角色已获权仍不禁止它在 aperture 未闭合时参与完整
enclosing 证明。
若 aperture 只有单侧 direct anchor、另一侧依赖固定 H 推导，或者仍有多个离散 aperture 解，则
唯一且直接证明的 enclosing pair 可以成为更强的输出 authority。Enclosing pair 不声称自己是
照片 aperture，只证明它完整包住可接受的照片区域。

Enclosing pair 以 source 已闭合的 `fixed_height_px` 与 canonical H 检查包含关系；它的两条直接支撑
本身拥有输出权限，不读取、消费或阻断于 `ApertureAspectRatioAuthority`。比例 authority 只在 aperture
缺少一侧、需要由 W 推导 H 时生效，不能重复接管已经预闭合的 enclosing support。

外框搜索先用每条已闭合原边的测线和纵向范围核对成对必要条件。已有全源连续性的原边须有原测线区间。
其余原边还须有三个独立支持区域，并用自己的测线覆盖每组完整长轴的首尾。原始 coarse side 在两面闭合后
核对同一条件。条件筛查按原边数与长轴域组数计访问，保留原 aperture 与 membership 账本。进入配对的
每次证明仍按尝试计入原共享 Cross 上限，候选完整性与正式几何权限沿用上述条件。

这里的 `support_span` 只由这对直接 observation 的 `observed_span.maximum` 拥有。输出 footprint
是同一 placement 多个联合可行状态的并集，不能把不同状态的 top 与 bottom 组合成新的高度，因而
不能用其包围盒反向计算 enclosing budget。

已闭合 phase 的完整逐照片集合可在首次共同输出前，为原 scoped、三区域、source-spanning 的直接
支撑测量两端各自最近的原 query lattice 邻居。两段均限制在已独立确定的该照片共同内部，只读取
完整落在该区间内的整数测线。仅覆盖父边端点的段不启动追加测量。原父边的全部测线和完整位置区间
继续参加联合域核验。测量使用完整原 TOP／BOTTOM 窗口、共同 baseline 和原归一化，两个窗口共用
所需行，各自保留完整峰清单。每段必须与原端点的实际原峰同极性四连通、逐行覆盖且不触测量走廊侧边。
普通和开发报告回链原照片共同内部、原采样网格和新增完整测线。
原采样行的信号来源、组侧翼与所有仍物理相容的峰来源另行核对。

一条密集测线的可信峰组触及原搜索窗口边界时，可在同一 baseline、归一化、峰选择器和原图坐标上
补测该行的完整可观测范围。同一测线只补测一次，覆盖所有提出该行的原支撑。原窗口内的可信信号、
完整物理相容峰清单及原候选必须逐项一致，两侧均须观察到不活动的侧翼，峰仍须通过原双窗口的唯一性。
该证据只补足峰组观察范围，沿用原连通域、同照片范围、全部测点区间和成员联合检查。额外测量先预留
已获权约束的消费工作量，独立费用和测线记录随原批次回放。补测超界或出现新竞争时沿用原结果。

同一父边还可核验任意相邻的原始测点之间的整段。两端必须拥有同一原查询源签名与完整原峰区间，
同属一份四连通组件，逐行的唯一性、组侧翼和完整物理域继续核验。原首端和末端的内侧相邻段允许
补读缺测行。其余内段使用两条同归一化原走廊已完整测量的公共行域。证据合并时逐点保留原区间。
先验证已可用于完整集合的外侧连接可以与同父内段合并使用，再核验只有内段的新约束是否与全部原
解释相容。互斥时保留此前可联合使用的几何约束。所有经过验证的原始测量区间仍用于固定窗口的像素
保护，并沿用原外推角度包络。原父边及完整竞争成员由生产和报告共同回放。

密集行有多个相容峰时，先将全部唯一行编译为共同物理域，再把所有竞争行的完整区间 hull 一起
相交；只有被这个完整联合域严格排除的分支才可删除。仍有多峰、断开、缺证或空域时，不产生新约束，
原解释继续保留。成功证明保存原 raw 与全部新实测行的完整区间，只收紧同一原支撑的坐标／斜率域。
约束由 `FormatPlacement.native_support_connections` 消费，同一父边用于该集合的全部 enclosing
成员组合；原 `CrossRoleBinding`、AP 角色、rank、scope lattice、W／H、照片序号、真实终端及完整成员
集合保持。历史解释和未闭合 phase 不借用该证明。

输出必须另外保护所有新 raw 区间。完整序列 span 包含全部实测 trace 时，用原有限二进制端点的精确
整数凸包保留所有线性方向极值，并保留极值 trace 的完整区间；部分 span 不能借此删点。共同输出先
核对同一父边的全部成员均满足完整 span 消费条件，再用原支撑多边形核验位置和方向的联合域。
任一成员产生单边冲突时，该父边在整集合沿用原约束。两份新约束单独相容而联合冲突时，两条父边
均沿用原约束。全部实测和原成员继续保留，恢复原约束后的所有解释完整通过后续保护及预算检查。
每个成员最多预留三次同域检查，普通报告以同一计算重放。未追加测量的中段保留原稀疏账本，域外
方向保护按实际新增范围计算。

## 9. Compose、竞争、闭环与 holder fill

`compose_format_placement` 一次把 `TemplateSpec + SequenceFit + CrossFit` 编译为全部 source-axis
固定 frame；resolved phase 可以同时绑定与该 fit identity 完全一致的 `GlobalLatticeAuthority`，其它状态
不得把诊断 authority 送入输出投影。之后检查：

- W/H、pitch、cross offset 与 format/source authority 相容；
- ordinal 单调、frame 不交叉；
- first/last、separator、top/bottom 和总跨度闭环；
- 双 lane 的共享尺度与 slot identity 相容。

直接绑定的 sequence start/end 把自己的 native coordinate、full interval、统计 fit 与完整物理线族交给
最终 placement；Grid coordinate 只保留为模型诊断。Placement 仍保持 source-axis，不沿拟合直线旋转
frame；实际可达位置与两轴保护的消费合同见第 10 节。只有一侧直接可见时，固定 W 推导 opposite，
并平移同一条直线证据；两侧都直接可见时各自保留独立 observation，不把远处 model residual 复制到本 Frame。
双侧 native 代表位置须保持正向跨度，完整原生宽度域须与 compiled physical W 相交；不能把代表差值当作
额外的精确 W 约束而丢弃仍可行的完整域。单侧或推导位置仍按原 canonical W 核验，固定尺寸和完整联合
可行集合继续由原输出保护及预算检查负责，不移动直接位置或缩窄其完整测量区间。

共同 phase／W／pitch／local delta 的物理可行系统由 `template_feasible_geometry.sequence_feasible_system`
独占。已编译 nominal 状态复用其完整参数／角色包络、原获权 native full anchor、实测 signed gap
与同状态尺度关系。尚无 nominal 状态但已有匹配且 `supported` 的 `GlobalLatticeAuthority` 时，
cycle 使用 `0 ≤ cycle ≤ pitch` 的同状态闭包，保留原 W／pitch／gap、local delta 和该 authority 的全部
原生完整坐标及独立 absolute-phase 约束；不得消费一次最小二乘残差生成的 cycle／absolute phase
范围或 `model_full_role_intervals_px`。后者对未观察角色仍可能只是从拟合 phase 传播的范围，
字段名 `full` 不能代替来源证明。该改正不新增变量、求解或角色权限，约束行数不超过原上界。
没有获权 global／nominal 状态的调用仍只生成原条件提案，不授予 Grid 或反证资格；原生关联
继续在权限不齐时停止。较窄的统计 `model_role_intervals_px`、残差 phase 和重建后的 fit hull 均不得
删除获权完整物理约束允许的状态；source W 重建也不能间接缩窄输出保护。原代表点及其独立
相容性检查保持，不从扩大的域另选有利代表点。

### 9.1 当前选择合同

当前 production 只使用 typed hard facts 和证据职责，不使用加权总分、confidence 补偿、top-K、
投票或样片/format 特判。同一 template identity、integer offset、local topology 与独立物理 support
下，相交的 role interval 与互补 observation bindings 可以联合成一个连续 placement；同一 role 的不同
物理 support、不同坐标、ordinal、local topology、boundary use 或 required source footprint 是离散竞争。
当前未启用评分选择，硬事实不能区分离散解释且第 10 节的共同输出证明不成立时仍进入 review。
这不是要求证明唯一真实边界；目标是选择一份满足直接可用合同的已有裁切，并保留竞争解释。

这是一项当前实现边界，不是对校准概率选择的永久禁令。未经校准的 score 不得拥有最终决定权；
合法 runner 也不因“仍然合法”而被定义为永久阻断项。

### 9.2 离线可用性排序与自动权限边界

当前离线开发直接评价已有有界候选的最终 footprint，不等待全部 nominal 自动通过或独立校准数据齐备。
评分不能创建、移动、修补 geometry、重读像素或复活被硬合同淘汰的候选；sample ID、文件名、
nominal/challenge 角色和黄金答案不能成为 Runtime feature。标签表示候选是否满足统一黄金安全合同，
允许同一 task 有多份安全候选，不能按候选概率和为 1 或距红线最近强造唯一正例。

Runtime 仍由第 9.1 节的硬事实选择。排名分数不是可用概率，也不授予自动输出权限。正式概率选择必须有
冻结的适用范围、风险阈值、证据覆盖、OOD 与拒绝规则；高分不能抵消真实反证。Margin 只作诊断，
多个候选均通过经验证的准入时可以按稳定规则选择一份，不要求唯一真实边界或显著领先。
保留 runner，不合并离散候选外包框或事后扩大固定窗口。

开发首先报告有界候选集合的黄金可用率：是否至少一份可用、是否多份可用、可用但被歧义拒绝，以及全部
不可用的 source。只有前两类可能靠选择改善；所有候选都错时继续修复生成。标签独立评价每份最终
footprint，不读取 Runtime 决定来制造正例。内部预算等风险代理必须先与真实黄金结果对照，不能把代理
全部永久硬化后再期待评分提高覆盖，也不能未经验证整体关闭它们。

保留集合固定为每条 lane 已组成的 best、单个 canonical runner、至多一份正交 Cross runner 提案及
至多一份有条件 Cross 提案，最多四个 placement，不是整个 phase/cross 搜索空间。先尝试已有 phase
runner；primary phase 与已有 Cross runner 独立组成一份备选，使用 primary 自身的 lattice authority。
已有 phase runner 无法组成不同 placement 时，Cross 备选填充原 runner；否则通过
`cross_runner_proposal_placement_id` 另行保留，不能成为 selected、canonical runner 或 source proposal
的失败替代。相同 placement identity 只物化一次；组成失败保持原失败，不新增 Cross 求解。两种路径
各用对应 phase 的原有约束，不能借用另一 phase 的 source W，也不清除原失败。Canonical selection
仍只消费原 primary 与单个 runner。有条件 Cross 提案只与 primary phase 及其已有 lattice authority
组成另一份提案，不能占用 runner 位置或成为 selected placement；不展开 phase/cross 笛卡尔积。
每个 placement 由同一 production projection
与 output owner 恰好物化一次完整 footprint 或 typed unavailable；primary 与 alternative 分开保存，选中输出
直接复用 primary。Primary 投影失败时撤下原拟合 winner，保留 placement 与原始投影 failure；
不能选择没有完整 footprint 的方案，也不因此晋升 runner。报告和黄金分析只读取这些同次 runtime facts，不重新求解几何。物化次数与实际逐 slot
输出评估次数进入工作量 receipt，分别不超过 4 与全部保留 placement 的 slot 总数。

Cross 的物理竞争与 enclosing-support 判定均未解决后，两个已有展示位置可优先保留统计 H 与当前
完整 fixed-H 区间相交的 direct aperture pair。选择只读取本权限视图已经物化的完整分组；存在独立支持
分组时仍只在该支持类别中选择。按原分组顺序稳定保留两份，只有统计相容分类改善时才替换展示，全部
不相容时保持原结果。原分组全集、顺序、完整物理范围、支持状态、failure、winner 和已发生费用不变。
有条件视图已保留的 family 提案继续占有一个展示位置，不被两份 canonical 分组挤掉。
既有 retained Review 继续使用统计代表与全部原生保护，并以
`statistical_height_priority_registered_role_pair` 记录选择依据；原完整物理投影的分组不切换投影语义。
这项分类不授予角色或自动批准权限，不证明其它分组不存在，也不增加配对、拟合或输出位置；扫描工作
为已有分组数的线性上界，分组数仍受原实际 fit 次数约束，临时选择最多保留两份引用。

仅在上述统计 H 优先保留的两份直接边对仍为 `non_equivalent_fits` 时，可用完整外框账本核对展示位置。
两份均须为同一支持类别的无条件直接孔径边对，各自的统计 H 必须与本组固定 H 区间相交。
要求已有完整的外框输出检查资格，至少一份无条件外框。只比较同一参考测线上的统计位置与每组
`enclosing_support_pair` 的实测完整外边区间，不用以外框中心反推的固定 H 边界。首选必须在同一侧
严格越过全部外框，备选两侧必须严格位于全部外框内，含有条件外框。仅此时交换两个展示位置，
记录 `enclosed_statistical_role_pair`。相切、不同侧越界、外框不一致均保持原序。原分组和条件提案、
完整物理区间、失败与空 winner 不变。扫描每组外框一次，使用常数额外空间，不增加拟合或输出次数。

黄金逐候选标签仍由唯一方向性 comparator 产生；保留集合中没有安全候选，不能外推为所有潜在裁切均不可用。
第 11 节的独立 phase Review 记录另计，原单 placement 集合上限为三十四份，完整共同输出最多一份；
第 8.1 节的单 parent 实测尺寸 recipe 可借未占用位置，全部 retained 输出总数仍不超过三十五。
独立 Review 不能进入 canonical selection。
Gold record 在同一 source SHA、format/count 身份下保存每份 placement ID、canonical 或独立 Review 角色、实际
footprint、typed generation failure 与带 physical frame ID 的逐帧诊断。集合按 task 计数，不将不同 count
的同源任务混成一个答案；多正例不归一化，unavailable 不产生负例。可用但有 placement 歧义的统计只消费
明确的 discrete phase ambiguity 或 non-equivalent Cross fits，不将 coverage 缺口或所有 Review 算作歧义。
集合物化本身不增加评分、准入权限、content requery 或自动输出，只建立特征/排序可复核的输入与标签。
开发排序的 `canonical_*` 诊断统计包含已有原始拟合的 Cross 备选；该描述性分组不扩大 Runtime
canonical selection 的两份权限集合。
Primary 尚无 placement identity 而 runner 已能物化时，集合保留 runner 的原角色，不伪造 primary，也不丢弃该候选。

候选特征由 `template_acceptability_features.py` 独占，冻结为
`x5crop_placement_acceptability_features_v3` 的 30 个非负数值字段，定义、顺序、单位和来源字段由
`PLACEMENT_FEATURE_DEFINITIONS` 统一登记。它只读取同一 placement 的锚点/角色账本、W/H/pitch、
residual、Cross 支持、Contact/Overlap、direction、saturation 与输出预算；独立锚点按 evidence group
去重，不能把 best 的角色权限或 coverage 复制到 runner。Observation、evidence group、template、source
geometry 和 output identity 保留为 provenance，不编码为数值特征；sample ID、文件名、黄金与 cohort
不在提取函数输入中。比例量按当前模板 count、尺度或实际跨度归一化，不构造逐 Frame 尺寸自由度。
`not_applicable`、`evidence_unavailable` 与 `proposal_unavailable` 分开保留；缺失值是 `None`，不是测量值 0。
源截断的两个特征将各 slot 的 mandatory 长轴跨度在真实 TIFF 像素单元域
`[-0.5, extent-0.5]` 两端之外的长度分别求和，再除以全部 slot 的完整长轴跨度之和，按小、大排列。
它们不依赖扫描方向或 slot 顺序，只描述已有 proposal，不授予截断、角色或自动输出权限；
无完整 proposal 时保持 `proposal_unavailable`。

每份已生成 proposal 使用 `template_direct_use_budget_assessment` 评价一次数值预算，正式 candidate 复用
对应 primary 的原结果；未生成时预算为空。Feature 只读取该结果，不重算预算、几何或像素。工作量 receipt
分别记录实际逐 slot 预算评价次数与 `30 × retained placement count` 个特征值；已有有界 slot/角色账本只做
线性归约，不新增搜索。Gold 逐候选保留这些同次事实，并单独汇总黄金标签与 proposal 数值预算的对应关系；
原 selected-candidate 预算与 CandidateGate 阻断统计仍是独立层级。

开发排序继续复用 `template_selection.py` 的有界竞争身份，黄金标签仍由
`tools/regression/gold_geometry.py` 独占，集合分析由现有 `gold_analysis.py` 扩展，不另建 detector 或黄金池。
离线排序由 `tools/regression/placement_ranking.py` 独占，使用当前源码绑定、无分析错误的黄金报告；
入口为 `tools/verify diagnostic --placement-ranking --analysis-root <gold-root> --output-root <new-root>`。
`x5crop_development_placement_ranking_v8` 同时评价 primary、runner、conditional 与独立 phase Review 的已生成提案；
全体最高分与只含 primary/runner/cross_runner 的最高分分别保存。有条件及独立 phase 提案只提供开发标签与分数，不取得
canonical selection 或自动输出权限；无完整 footprint 的候选不进入排序。
至少需要五个 source group。方法在查看该轮结果前冻结为
`source_balanced_standardized_ridge_ranking_v2`：source SHA 排序后循环分配五折，同源 count 变体同折；
每个 source 总权重相等，其内已生成候选等权。仅用训练折拟合各特征的观测均值与标准差；
加权总量、均值与方差使用固定顺序的 `math.fsum`，保持严格统计重放与来源哈希，不依赖 BLAS 的
浮点归约路径或数组地址。Ridge 目标、权重、训练/测试隔离及开发排序权限不变。
缺失项标准化后填 0，另加 30 个缺失指示量。常量与全缺失维度尺度为 1，全缺失中心为 0。
加权最小二乘使用固定 ridge 系数 0.1，截距不惩罚；不根据本轮结果搜索参数。分数无界，不称为概率。
每份已有候选独立学习安全标签，多正例不竞争归一化；unavailable 不参与训练或排序。
最大分数优先，精确同分沿用保留顺序；margin 只报告前两名差值，不授予或否决权限。
每个 task 的 `opposite_label_feature_collisions` 列出数值特征与缺失模式完全相同、黄金标签却相反的
候选组，`feature_collision_task_ids` 汇总对应 task。它只诊断现有特征无法区分的候选，不改变分数、
同分顺序、黄金标签或 Runtime 权限。

同一排序结果另作固定预算预筛实验：只在原记录 `budget_state=passed` 的已生成候选中，按原分数及保留
顺序取最高者；全体池与原 canonical 描述池分别报告。`failed`、`incomplete`、`not_evaluated` 都不满足
该条件，没有候选则记为弃选，不回退到未通过方案。该实验不重算预算、不改变训练集、特征、模型或分数，
不以黄金标签选框，也不把预算代理永久硬化为准入规则。
逐候选保留原预算状态，逐 task 保存筛选前后选择及标签；summary 分别统计安全、不安全、弃选、已选择
source 与含任一不安全选择的 source。同源 count 变体只贡献一个 source 分母；弃选不计为安全或已选择。
原首选安全而实验选错、原首选安全而实验弃选分别列出，不能合并覆盖回退与安全回退。
`budget_filter_scope=development_selection_experiment_not_admission` 与原 `admission_enabled=false`
共同冻结，模型分数、预算通过及该实验结果均不授予自动输出。

Artifact 分开保存 source-grouped out-of-fold 开发结果与全量拟合的 in-sample 结果，记录模型参数、训练
source、transform、feature/label schema、稳定规则、输入和工具 SHA；验证器核对分组、训练集统计、
ridge 正规方程、预测及聚合。数值范围与缺失模式只作开发支持诊断，尚未覆盖正式 format/profile/count/
topology OOD；`formal_ood_evaluated=false`、`calibration_id=null`、`admission_enabled=false`。
这些已查看开发 source 的分组评估不冒充独立 calibration 或 sealed acceptance。
开发排序与标签不反写当前 Runtime Gate；正式
可用性 assessment 最终仍沿 `CandidateGate → DecisionGate` 单向消费，不建立第二个终态 owner。

正式概率自动权限须冻结 feature/model/calibration/decision rule 的版本与来源、全部候选的选择 assessment、
校准 manifest 和工作量 receipt。Assessment 保留候选 identity、带单位和 missingness 的特征、provenance、
准入、coverage、OOD、拒绝原因与 hard-legality 证明，仍由 `CandidateGate → DecisionGate` 单向消费。
分数与校准概率分开保存，不能退化为不可解释的低 confidence。

独立 calibration 与 sealed acceptance 的 source-SHA 分区、盲测及失效规则由第 14 节拥有。准入前须声明
风险预算、校准样本量、可靠性曲线和自动区域危险率的单侧上界；阈值不能从 development 或 sealed 单张
结果反调。OOD 至少覆盖未校准的 format/profile/count/topology、必要特征缺失、measurement saturation、
超出校准支持范围的连续特征与未知候选结构，任一命中拒绝自动输出。

评分工作量限于 `O(K × F)`：K 为编译时有界 placement 数，F 为冻结特征数。不得新增 pixel query、
候选笛卡尔积、beam/DP、winner-specific requery 或第二 detector，仍须满足第 12、14 节工作与性能合同。
当前缺少独立 calibration、sealed cohort 与准入 receipt，因此只允许开发评估。

### 9.3 Holder fill

`PhotoGroupOuter` 只在 selection 后生成。`HolderFillAssessment` 逐侧计算 outer 与 lane authority
之间的空余，并仅用 W 判断：

```text
任一侧空余 >= W  → NOT_FILLED
两侧空余都 < W   → FILLED
区间跨过 W       → UNRESOLVED
```

不加邻接 gap，不重新搜索，不提供 phase。该事实只约束 `135-dual` 的两条完整 lane。

## 10. 联合物理保护与固定输出框

Runtime 先对保留的 placement 核算完整输出保护，再由选择和 Gate 决定整张 source 是否可输出；
不要求 placement 是唯一真实解释。第 9.2 节的候选可用性评估复用同一 footprint 与安全计算 owner，
使黄金标签对应真正会输出的 footprint，而不是评分专用近似框。候选评价不提交正式输出，不新增
candidate-dependent 像素读取，不合并离散候选。最终只有被选取并获准的一份 placement 进入输出事务：

```text
selected placement
→ PlacementFeasibleSet
→ JointPlacementEnvelope
→ mandatory / requested source footprints
→ explicit source-boundary saturation
→ OutputFootprint
→ authority + direct-use assessment
```

共同输出的准入证明必须覆盖完整的、仍有证据支持的竞争集合：逐格对应不能遗漏或重复，每个成员
分别核验自身的固定尺寸、源域、完整保护、权限与风险预算。内部角色名称或 binding 不同本身不证明
输出有风险，也不证明可以合并；不得删除不利成员、借用 primary 权限或用黄金选框。
原 best/runner、canonical 池及相对支持分离均不自动定义共同输出的完整成员集合。原始投影失败、
holder 准入排除、权限缺口、连续吸收与相对选择须分别保留依据；支持较少或未胜出不等于物理反证。
逐成员重放 Cross 还须从初始 source H 和自身 W 出发，重新编译纵向域及比例权限；相同的已选边界对
不授权复用另一成员的纵向权限、最终 H 或固定尺寸。测量区间相交本身也不授权新的共同尺寸代表。
固定长轴归属使用共同 H。原 TIFF 已独立证明单 lane 内每张照片的空间分区和顺序时，也可核验跨 phase 的共同输出。
两者均使用原固定窗口与逐成员保护预算 owner。
第 7.1 节的最终关联证明只覆盖实际保留的解释，不能把它当成完整 phase 集合证明。完整核验必须
区分 projection 失败、holder/source-domain 准入、残差不相容、连续吸收和仅相对未胜出；holder 排除
不能冒充物理反证，残差相容且未被连续吸收的其它成员也不能从共同输出集合消失。现有 Cross
纵向域若只编译了 best/runner，即使 Cross 已 resolved，也未证明其它 phase 成员的权限与输出预算。

逐格构造共同输出时，同一原始相位和全局长轴权限共用一套长轴方程。两条长边均缺少直接坐标时可复用
同一原序号的长轴投影点及其证明计数。每次只暂存最近求解的一格，在补读外缘前释放。每个成员仍独立核验
自己的 Cross 状态、保护与固定裁切预算。

`template_output.common_h_output_footprint` 在同一输出 owner 内核算固定 W 归属下的共同
裁切需求。输入为各 H 解释自己的 placement 和完整 native output，保留独立 envelope、保护量与
身份；逐帧合并全部 mandatory hull，requested 始终是同一 source 尺寸的一个固定矩形。
共同中心取可见 mandatory 并集的轴对齐包围框中心，成员换序不改变框。每个成员分别重算实际共同
窗口对其完整可见 mandatory 的包含，不复用 native 评价、不删除无法容纳的成员，也不扩大输出尺寸。
源域、TIFF 截断和内部 lane 越界复用 native output 的同一合同。
输入数量受原 `MAX_CROSS_PAIRS` 限制，缺项、重复、不同 W/slot/source 权限均拒绝。全图及逐照片集合
可在各自权限下保留同一照片的完整 aperture／enclosing 竞争，各成员预算保留
自身边界用途，摘要只要包含 enclosing 就使用 enclosing，不能借首成员的 aperture 语义。
该核算只证明所给集合的需求与预算。`template_common_output` 现从同一 Cross 求解器的两种完整分组
视图生成共同输出：固定已确定的 W，完整 `CrossFit` 相同才复用；任一组支持不足、归属搜索未完整
结束或边界用途无法完整核对时不生成共同解释集。`local_refinement_scope_count` 记录实际进入的精修作用域，
即使该作用域没有拟合出新线也计数；零次不代表全部物理解释已穷尽。每个局部作用域保存原 anchor、
完整 query 与逐 trace 的唯一最近选择、歧义或无候选状态，以及实际拟合和已登记 raw 覆盖。
只有完整查询、无歧义、所有选择点已被原 raw 观察覆盖，且真实拟合被原角色/方向条件结构性拒绝时，
该作用域才不再阻断共同输出。数值拟合失败、新增有效精修、未覆盖点或任何歧义继续阻断；重放相同
nearest 筛选不能代替对未选择竞争者的穷尽证明。报告从原查询重建全部 anchors、逐 trace 决策与拟合；
仅对运行内分配的标识做对应，其余物理字段必须完全一致。
每次 composition、实际或复用的 projection、逐帧输出及逐成员预算工作分别记账，继续受原 Cross pair
及 slot 上限约束。任一成员投影失败则共同输出整体不可用，保留全部成员和失败前实际工作；超预算成员
也完整保留。普通及开发报告保存同一诊断，校验器核对完整映射、源域和逐成员预算，不能借用原生预算。
共同输出以独立身份进入原 placement selection 和 Gate，不把任一 native 成员或 unresolved Cross 改写为
唯一解。`CommonHOutputAuthority` 要求每个归属作用域完整结束、每个 maximal raw union 确实进入原
Cross 输入；未搜索的作用域或数值拟合失败不能因总 receipt 为 complete 而消失。每个成员分别复用
比例与直接 H 相容性、局部 aperture domain 和原 enclosing-support owner；后者使用原 Cross input 的
fixed/canonical H，逐 pair 至多一次核验。存在 enclosing-support 解释时，普通 aperture 共同输出保持
不可批准，不能借用其预算语义。逐成员检查数量受原 `MAX_CROSS_PAIRS` 限制，不新增像素查询。
若全图直接边集合中同一对边还可以解释为扫描外框，且原 Cross 明确允许外框输出，
则在两种原 aperture 映射之外按原序附上全部 `enclosing_support_fits`，以独立的
`enclosing_member_indices` 标记。两类均须有无条件成员。依赖条件归属的外框只能与集合中
完全相同的直接边对共同受保护。每对候选外框按原位置、测线、方向、覆盖和投影逐项复核，
只有同一测量可覆盖该解释。保留独立的边界用途及成员预算，集合总数仍受原上限约束。
这种全图集合不得仅用 aperture 成员收紧源高度、借用逐照片域、单成员投影或后置尺寸恢复。
各成员按原尺寸和完整物理中心范围重新投影，所有格的共同窗口须逐一通过全体成员核验。
普通与开发报告均保留原映射、外框索引、边界用途及费用，开发报告从原竞争集合重建全部成员。

共同 enclosing 输出另从 Cross 已完成的完整 support candidate 集物化 `enclosing_support_fits`，不重新配对。
Canonical Cross 必须显式授予 `support_output_eligible`；仅 conditional 视图产生的 ledger 不能授予该资格，
唯一直接 aperture 的比例冲突分支也不允许被替代。全图共同路径还要求全部成员无 conditional 依赖、无独立
获权 direct aperture 竞争组、完整 membership，且全部局部精修作用域按上述条件闭合。该条件不改变原唯一 support 优先级。
每个成员恰好投影一次，完整 joint states 供全部 slot 复用；不复用缺少原投影的 native 输出缓存。各自的
完整 support 物理需求和局部 raw departure 共同进入 mandatory；共同 requested 对每个成员的
可见需求作包含检查。支持边的位置不确定性保留在原联合状态中，不能为了固定框而缩窄。
既有中心校准只适用于已选定唯一 support；共同成员使用 `common_member_center_authority` 的 unavailable
校准和完整物理中心范围，不扩大旧校准适用域。逐成员 authority 完整保留；Gate 摘要按 contradicted、
unavailable、supported 顺序取真实成员，不拼接各成员中心区间。报告从完整 Cross input 重放资格、候选
和原工作量，从各 fit 重推导中心 authority，并按每成员一次投影重放完整 envelope、mandatory
保护范围和共同包含检查；不信任自填资格、删除的竞争成员、缩窄的校准区间或保护范围。
内容 veto 检查实际共同 polygon；逐边预算摘要取全部成员的最坏值，完整成员证明仍保留。Nominal Grid、
holder fill、最终采样和报告均绑定共同身份；holder outer 覆盖每个成员的 W 区间。原生 proposal 继续用于
诊断，不冒充共同输出。最终仍须通过原 source、预算、内容及整张 Gate；黄金仅离线比较最终 polygon。
全图 enclosing 集合已完整获权且固定窗口超预算时，可复用同一源原分隔的精确扫描接点。至少两道彼此独立的
实测墙须确认同一扫描背景色。只为预算失败的原格复读其完整共同长轴保护区，逐原列核验外缘原 RGB，
各成员的直接画面范围和未证实的像素仍参与保护。使用原 W/H 及全体成员的保护和预算重建共同窗口，重建结果
仍须进入原内容检查、整源 Gate 和正式 TIFF。普通报告重放原墙、实测列和全部成员窗口，黄金从原 TIFF 复读。
报告 schema 为 280。

逐照片模式复用同一 `CommonHOutput` 和正式输出 owner：`frame_member_indices` 为每个 ordinal 保存
该照片的完整 canonical／conditional 集和独立 `enclosing_member_indices`，不因原 best 为 enclosing
而遗失其它 aperture 解释。统一长轴解释保持，逐照片求共同固定窗口，避免枚举
各照片解释的笛卡尔积。单成员集合也使用同一完整 mandatory hull 中心规则。每份 scoped placement
保留原完整长轴系统，但联合投影与输出只允许其具名 ordinal；其它 slot 不能借用它的局部 Cross。
纯 coarse enclosing 成员保持原无局部 scope 身份及完整投影，由完整父 assessment 与照片索引绑定
其实际输出 ordinal，不伪造原生测量 scope。其中心继续使用未校准的完整物理范围。原 AP-only 校准
路径保持；含 enclosing 时，独立输出尺寸证明可确定公共窗口而不改变任何成员 source。共同 authority
保留有序 `member_boundary_uses`，全部成员的比例、部分角色、中心、源域与预算各自核验。
完整映射、每个成员自身的范围／比例／保护和实际共同窗口预算全部通过后，才以独立共同身份参与原
Gate；原全图 Cross 状态保持。Holder fill／真实终端仅复用未改变的原 canonical outer placement，
原 W 不确定性保持；没有该独立 outer 时不能自动批准。

逐照片原生外框存在条件归属时，`template_cross_output_membership.py` 只接收原 Cross 未解决、
已获外框输出资格、无任何 aperture 组、无排除或测量替换的完整有序支撑对账本。所有边对须互异，
至少两对无条件成立。每条边均须同属该格的原测量域，具备直接角色权限、跨域连续性、三区域支持、
实测直线域与原测线位置区间。仍需通过原登记、归属、物理投影和覆盖检查。
`CommonOutputFootprint.enclosing_veto_indices` 按该格原顺序标明仅能否决的成员。只用无条件成员的
完整保护凸包定位固定框，尺寸来源不变。全部成员仍进入 mandatory、可见范围、饱和与逐成员预算，
任一条件成员放不下即失败。不得借其移动窗口或提供尺寸。按原成员重建索引，额外计入两次凸包上界
及每成员 64 个逻辑操作。全图、共同相位和有 aperture 竞争的既有规则保持。报告 schema 为 304。

`PlacementFeasibleSet` 保留同一 observation bindings、ordinal topology、boundary use 和 placement
identity 下仍合法的 W、未观察 Grid role、local delta 与 cross 联合状态；直接 sequence role 从自己的
native interval 投影，不能被全局 Grid 拉回。直接 enclosing pair 额外保留自己的 same-state slope。
每个 frame 的边界极值从这个低维联合集合求出，再加入相对实际可行位置仍需保护的 line outward
departure；不把同一 residual 重复相加，不吸收 runner-up，也不重新读取像素。
由一侧直接边与共同 W 推导 opposite 时，输出保护用的直线位置区间与 full position 必须传播同一份
有符号完整 W interval，保留原 observation identity、reference trace 与方向区间。不能用只平移 canonical W
的直线减去包含完整 W 的位置区间，否则 W 的不确定性会抵消仍需保护的方向 departure。完整 W 只在
联合位置中计入一次，已由原直接边 full interval 覆盖的 departure 不再重复添加。

Sequence 输出保留原 `physical_line_region` 的联合位置/斜率，按该 frame 全部实际
`JointFrameState` 的对应 native 位置范围裁切；有符号 W 只作为同一线族的位置位移。
统计 fit 仍是代表，不能替代物理线族；非空物理线族与可达位置裁空时明确报错，不能退回较窄的 fit。
Report 同时校验 registered observation、phase binding、frame line 与这一次 W 位移的完整来源。
长轴独立连接约束随直接与 opposite 推导完整传播；输出使用共同物理域，并独立保护全部新增密集行的
完整 raw interval。Opposite 的 raw departure 只减去同一 Frame、同一 observation 的直接边在该状态中
的实际位置，消去共享 W 位移，再按输出角色与正反方向取外侧保护；不能将独立 W 边际与已移位位置重复组合。

Cross observation 同样保留全部原始 physical interval 与原 4° 上限确定的联合位置/斜率域。
该域在 measurement 拟合结束时计算一次，只用于输出保护，不替换代表位置、分组、角色、fixed H 或选择。
完整方向保护分别投影该物理域与原统计位置/统计方向族，取极值并集；不得把统计位置窄带与物理方向
边际交叉组合，也不得将物理域裁到统计位置窄带。原逐 trace 完整区间仍独立保护局部 departure。
原始区间的共同直线域为空时，保留现有残差方向与逐点保护；Review 的统计投影模式继续显式使用统计族。
Registration、prepared lane 和 report 绑定同一物理域与原始 trace；开发校验从原查询区间重建该域。
每条 observation 增加一次至多 2N 个半平面裁剪，工作量 `O(N²)`、临时与保留顶点 `O(N)`；每帧只投影
已保存顶点，不增加像素读取、拟合、候选或输出状态数量。

Sharp enclosing side 取得第 6.4 节的独立原峰关联后，原 observation、pair、三区域 raw 区间及 observed
direction 保持。关联在原 coarse 位置／共享方向域内，按原 coarse straight residual 和完整原生 raw
半平面预编译一次联合直线域，供各候选在同一 slope 下消费；不借用较窄的原生统计位置边际。
完整原生区间另进入局部 outward departure 的最大值及原 endpoint 准入闭合，不与重复观察相加。
连续测量域只扩到关联原生线的实际首末 trace；域外仍使用原 coarse 与原生完整 observed direction
的 hull 保护外推。完整物理交集为空时不生成该关联，不以窄统计 fit 补救。

`APERTURE_PAIR` 的两轴保护相互影响：短轴外扩会增加 sequence 斜线在角点处的位移，
长轴外扩也会增加 top/bottom 的位移。先建立原完整 frame span；实际输出具备真实 TIFF extent 时，
将用于另一轴线族投影的跨度限制到相交的真实像素单元域，再求逐边 signed departure；
闭合后的最终 aperture 投影也使用同一真实源域。
对相交区间 A、源域 S 和包含零的外扩 D，有 `(A+D)∩S ⊆ (A∩S)+D`；后续仍执行原完整外扩闭合，
因此图外支撑不会在另一轴形成虚假可见需求。初始跨度与源域不相交时保留原跨度，因为外扩仍可能
跨越间隔进入源域。source extent 只来自真实 TIFF，不能使用内部 lane、模型框、统计位置窄带或预期输出窗口。
原位置／角度、联合域、H、所有 raw 与角色权限保持；可见保护不替代范围准入、source-clipped 分类或 Gate。
Enclosing 支撑继续使用自己的完整 span 与原保护合同。没有 source 上下文的纯物理投影也保留原完整跨度。
保留已经由位置包络覆盖的负余量。每个 aperture state 使用各边自己的 signed departure 和完整绝对
斜率：令 `k=PIXEL_CENTER_EXTENT_PX`，长轴侧为 `a_s=k+d_s, m_s`，短轴侧为 `b_t=k+d_t, n_t`。
两轴最大保护量满足 `X=max(k, max_s(a_s+m_s*Y))`、`Y=max(k, max_t(b_t+n_t*X))`。
代入后直接求最小闭合上界：

```text
X = max(k, max_s(a_s+m_s*k), max_s,t((a_s+m_s*b_t)/(1-m_s*n_t)))
Y = max(k, max_t(b_t+n_t*X))
```

四组 `m_s*n_t` 全部须小于 1；仅增加固定四组算术，不新增求解器或数值迭代。
各边最终消费 `k+max(0,d_side+slope_side*other_axis_bound)`，位置偏差与斜率保持同边对应，
不把不同边的最大值重新组合。Enclosing support 继续对全 frame state 使用原共享
`rx,ry,M,N` 上界及 `dx=(rx+M*ry)/(1-M*N)`、`dy=(ry+N*rx)/(1-M*N)`；其共享 slope 与外推合同不变。
只对 mandatory 闭合物理保护；固定 requested 不参与求解、不再添加基础或 topology bleed。

同一 frame 的全部可行 reference 状态共享原始 Cross trace 准入账本，包含中间状态的完整跨度。
外扩后新进入保护范围的 raw endpoint 保留其完整位置区间，并对全部状态重新求保护；每次继续都必须
新增一个已登记 endpoint，最多执行 `N_endpoint+1` 轮。该过程不增加 pixel query、candidate、
几何求解器或数值收敛迭代。Enclosing support 仍使用下述同状态 support 合同。

逐照片 aperture 的实测长边若有该格独立原生方向与完整联合域，原测线范围使用其自身物理位置和方向。
超出原测线时，从最近的原测线端点投影完整原位置家族，再加入未测距离对应的方向保护量。聚合测量只用实际
登记的中心测线。推导的相对长边继续保留原完整方向余量，原两轴闭合和全部 raw 保护仍逐状态评估。

准入闭合后，aperture 保留每个状态的 START/END 总保护量，只做一次 Cross 重投影：取该状态实际
长轴端点与原 frame span 的并集范围，重新投影完整物理/统计线族，并保留旧共享账本中的全部 raw
区间。TOP/BOTTOM 直接消费该范围的真实 departure，不再消费对称 `N*dx` 上界；不再次缩短长轴、
重选 raw、混合不同状态或用旧新结果逐状态截取。每状态新范围包含于旧 `span±dx`，需求不超过原闭合
上界，所以左右保护仍充分，无须新增闭合轮次。Mandatory 使用自身含全部物理保护的端点。

上述 aperture 上下界证明使用源轴对齐输出。固定 direction、正 W/H 下，帧内固定的
线族、斜率界、sequence extent 与 raw 账本使长轴 expansion 为状态的凸函数，实际左端凹、右端凸。
逐边闭合中的 `a_s,b_t` 随状态为凸函数，`m_s,n_t` 在 frame 内固定且非负，各分母为正的常数；
四组候选的最大值仍为凸函数，因此逐边闭合保留同一 vertex-hull 证明。
任一固定 Cross 直线按斜率符号选择这两个端点，其下界凹、上界凸；完整线族与 raw 并集仍保留该性质。
直接边的位置抵消、推导 opposite 的有符号同状态 H 都是仿射项，因此最终 TOP 凹、BOTTOM 凸。
状态矩形在任意方向的支撑函数均凸，原 `JointFrameState` 顶点的 footprint hull 覆盖全部连续中间状态。
每帧只增加每状态一次完整线族和原始区间投影，复杂度 `O(N_state * (N_vertex + N_raw))`，
不增加状态、查询、拟合或通用 solver。

成片基准尺寸由 `SourceScanGeometry.fixed_output_size` 唯一产生。原生输出的 W/H 分别取对应
`JointAxisGeometry.canonical_state()` 的可行顶点重心对应的源像素 extent；不用每格 END−START、
support span、独立区间中点或黄金坐标重新估计。所有 lane、slot、retained placement 与共同输出
各自绑定同一 `SourceFixedOutputSize`：`source_geometry_id`、`frame_width_px`、`frame_height_px`、
`margin_ratio_per_side=0.03`。Source 状态无法共同闭合时不能获得整张自动输出权限。
唯一直接 H 与第 8.1 节的完整直接 H 解释集合都可在输出组成前校准 source H；校准不读取输出预算。
对无额外分隔保护带、原生片基分区和双侧扫描外缘已连通的整条胶片，
`native_scan_rail_height.py` 复查扫描外缘是否被当作相机片门。只读首尾之间的完整分区，
每区从首个完整画面单元结束到末个完整单元开始，全部已登记 Cross 测线须覆盖三区。
沿两侧从外向内，在每条测线所属原连通块的首个切点各读一个半径为 B+2g 的原始 RGB 窗口。
B、g 及短核沿用原片基测量。每个切点必须分别通过双尺度有向反差、外侧整段宽核逐像素近白
（各通道不低于 65535−NATIVE_CODE）和内侧短核中位色属于原分隔片基色域的检查。
同一侧每条线的内侧宽核还须中位色在域内、过半像素在域内、无连续 g 个脱域像素。

只有整源排列和 Cross 都已解决、Cross 无第二名和条件家族、两侧均为已授权三区直接边时，
才逐线核对同坐标原始位置区间包含各自的切点。上述宽核一侧的接点到原区间最内端须小于 B，
且 H 兼容区间下界须大于每条线两切点距离减 B 加 g。先检查原 H 交集非空。
原 H 无观测且没有消耗比例推高时，这对扫描外缘不能缩窄相机 H，保留原先完整可行域。
该反证不提供新边线、尺寸、序号或批准权限，不传给独立排列成员和逐格 Cross。
所有原位置区间、角点、强制保护、竞争和最终预算仍须通过。缺测、缺区、外缘中断或预算不足
均不触发此反证。按分区数与测线数的乘积预留计划工作量，按全部双侧像素数与色域平面数
预留读取、计算和存储开销。报告保留读到的原始 RGB（含未通过的读数）和接点，
按相同计划重放，黄金从原 TIFF 重测。
第 8.1 节的独立逐照片 sizing source 只替换完整共同输出的固定尺寸身份；各原生成员仍绑定原尺寸和
物理 source。共同包含预算对实际公共窗口重新计算，不能用改写 native 固定尺寸绕过原生归属校验。

```text
成片目标 A = 1.06 × W，B = 1.06 × H
s = sin(min(0.35°, atan(120 / 源长轴像素数)))
k = max(1/1.06, min((floor(A)−1)/(A+sB), (floor(B)−1)/(B+sA)))
单格两轴初值 = min(原保护上限, max(本轴目标 × k, 本格本轴完整可见保护要求))
两轴可覆盖且面积超过 AB 时，仍在初始目标的轴取 max(本轴完整保护要求, AB / 超目标轴尺寸)
```

成片每边以 3% 为目标，沿片带与跨片带可以不同。保留原有物理搜索、测量误差和最大可接纳
保护跨度（各轴基准的 1.10 倍）。上限只限制可接纳的不确定性，不作默认尺寸或失败兜底。
所需保护超过上限，或覆盖任一成员失败，均不得批准。禁止先生成宽边成片再读回重裁。

原图长短轴分别为 a、b 时，允许的纠偏角内外接框长轴不超过 a+sb，短轴同理。连续跨度 D
向外取整最多占 `ceil(D)+1` 个像素单元。按上述两轴限制取保留基准比例的共同系数，只压缩
可选留白。已到物理画幅或保护要求时以保护为先，不能为满足目标裁掉内容或扣除源外义务。
角度和端点上限与最终纠偏共用 `geometry/affine.py` 的常量。实际角度观测只在批准后发生，
即使关闭纠偏，原图窗口也相同。最终仍用实际变换投影四角并向外取整，原图内的损伤不能靠取整抵消。

报告 schema 474 中，原生与共同提案保留自己的测量、原始强制保护多边形和逐格包含检查。
`direct_composition.py` 从整源完整集合直接求 `source_composition`。各通道和格位共享
物理标定。每格的 `joint_spans_px` 仅联合这张照片的全部有效解释、附加保护及推算周期要求。
整源 `width_px` 和 `height_px` 只汇总两个最大值，不参与定位，实际 TIFF 尺寸可以逐张不同。
实测分区的可用位置按各格宽度和实际排列顺序计算。只有否决权的解释按相对独立中心的两侧最远距离
计算所需跨度，不能用它来确定中心。共同高度解释中若中间一整格两端都依赖推算，还需容纳
最宽允许画幅、已登记的最小片间距和最清楚的直接定位边的区间宽度，防止把模板格心当作
已实测的位置。额外可变片间距不算画面，不重复叠加外推到片头的相位变化。这项保护
不产生序号或边界证据。短曝光已有的整格及横向范围、条纹路径中替换前的定位区间与原始
测量半窗，均在求共同窗口前按物理方向纳入 `WindowGuard`，并用最终框重放原来的序号检查。
恰好容纳实测区间时直接取所测起点；中心换算若向内舍入，恢复原端点，禁止放宽验收容差。
选择窗口时复用原有测量，按格、原保护顶点和存活成员遍历，不重新读像素、不重新求解排列，
不增加候选名额。正式选择前对最终尺寸做内容否决，逐格重新核对整个保护包络及
每个成员、真实源边、照片归属和内容；通过后由原 Gate 和原图采样路径一次写出。

可选留白中还有只具否决权的范围，按本格分别记入 `WindowGuard`。原生开口两边直接获权、
使用完整物理方向且没有额外原生接续时，若一侧全部测线都在本格以外，将每条原测线的完整位置
区间按方向两端投至本格长轴两端，向外保留过渡宽度。共同高度方案若一端由另一端的同一实测线
推算，在该线原参考处用实测位置区间和本片允许的最大画幅宽度重新求外界，逐格并入所有适用成员。
若两侧分隔和相邻两格均已独立实测，且完整过片证明覆盖本格所有成员，采用不含本格的相邻
两份实测宽度区间的外包上限。两侧原始读数、各成员完整位置及过片证明仍须全部保留。
不在已推算位置上再加一次宽度。实测过片复核若已完整容纳此范围可沿用，否则保留原窗及上述限制。
原生开口分区有原始宽度或栅格测量且未用整轴定位时，复核全部存活相位成员。直接获权的开口边
有完整方向、没有贯通全片且缺联合直线域时，测线间也可能有缺口。对这条边的所有原始位置
区间与方向端点作上述外推，即使本格位于首末测线之间也保留。原生接续或粗测约束仍按原路径处理。
逐列复核背景时将附加范围与本格原生见证和强制保护取并集，逐侧限制可收窄量。

有推算周期的共同高度窗口若未取得过片收窄证明，按格合并所有成员的推算侧。原登记账本中
位于本格短轴范围、完整位置区间与原窗长轴相交像素接触的同向原峰，即使弱或未形成接点，
也按实际源轴低端正向、高端负向，保留完整区间的外端和一个过渡间隔。两端都推算时分别检查，
仅否决定位的成员不改变原中心。已有过片证明仍保留其原始范围、所有成员和独立复核。
上述复核最多锁定本侧现有留白，不缩减任何既有保护，不替代远处缺失的本格实测，不提供新准入。
设格数 N、存活成员及绑定总数 M、登记测线与峰总数 T，至多 O(N(M+T)) 次标量操作，
额外暂存 O(N+M)，无新增采样、候选或拟合。
整片复核另一轴时重建相同限制，不能把单格新增的限制误判为整片换过排列。

**用不同照片的成对测线确认可选短轴留白**。单通道原生提案或逐格共同高度提案通过原余量、
无需推算周期时，`aperture_height_margin.py` 在内容否决前复用已登记的原图测线。每个成员的
两侧必须均为直接获权的照片边，共用测线，保有完整位置、方向和联合直线域。片夹边、条件线族、
额外粗细关联或接续约束不参与本项收窄。按两端完整位置和倾斜投影取各成员共同的格内区间，
同站两面原测量核都要落在格内，且共同覆盖三个独立区域。每站用两侧完整区间之差复核同一 H，
另取一张测量核范围完全分开的照片互证。先核对所有具备完整证明的格位有共同可行高度，
再由测量核上界最小或下界最大的格位见证空间独立性。交集只用于一致性检查，不据此缩减原 H。

逐格保留原强制保护、全部成员可行角点、全窗两端的位置与方向投影、联合域及所有窗内原峰，
包括未配对的测线。按相邻格内共同测线的中点划分原窗口，首尾延伸到原窗口两端。
每站原峰在原过渡间隔外再保留该站到所辖两端的较大距离乘以允许最大斜率，向上取整。
每个位置至少由一站完整覆盖。未配对或测量核超出格内的原峰仍加全窗各站中的最大余量。
短轴两边只能在上述保护外等量减去整像素，并保留本源标定高度、原高度域上限和独立测量提供的
完整高度上界。已采用或复用扫描外缘修正的格位不参与本项收窄，也不能互证其他格的高度。
终端修正、本轴附加保护、仅否决定位或截断的格位不叠加收窄。另一轴有额外限制时，
只有保持其全范围不动并在复核时重新证明完整包含，才可单独复核本轴。两种成对测量各自记录
另一轴的原附加区间，重放时逐端核对。缺失或替换区间即使仍位于成片内也不接受。

长短轴分别有独立依据时可同时减少留白。长轴仅限无需推算周期、两端直接实测的
`MeasuredTransportPair` 或下述 `PairedWidthMargin`。前者不得借用接点、片尾、相邻格推算或
其他附加约束。短轴核验覆盖原长轴全宽，长轴投影覆盖原短轴全高。两者都不能借用另一轴
收窄后的范围丢弃原读数。保留每轴原始分配，按合并后的四角重算每个成员余量。
原窗口保留在提案中。`aperture_height` 记录原范围、保护范围、成员、独立格序和高度依据。
交付与黄金校验从同一原始像素目标一次重建两轴，逐轴核对实际位置和尺寸。
正式报告与开发验证从原提案和全部已登记测线重算，不能由交付窗口指定互证格或删去不利读数。

每轮至多扫描一遍成员集合。按格累计成员数 M、成员涉及的测线与投影顶点总数 T、格数 N，
时间为 O(M+T+N)，临时量为 O(M+N+单成员最大测线与顶点数)，保留量为 O(N+M)。
沿用原测量、成员和格数上限，在内容否决前与整源装配时各核对一次。不增加图像读取、候选或拟合。

**长轴留白与推算周期**。单通道的原生提案或共同高度提案先按原尺寸、周期和预算检验。
仅对原本合格、未调整终端和扫描背景的格位，在内容检查前复用原生相位锚点或下述完整实测边对。两端实测时，
观测、证据组、绑定组及相关组不得共用。全部成员须核对原格序、角色、观测、完整区间和直线域。
位置偏移、接续、分区定位、否决定位、附加保护、饱和或边线互相跨越时保留原窗口。
按原短轴两端投影完整位置和方向组合及联合域顶点，边间距范围须与共同 W 相容。
有推算周期时，仅处理原长轴恰由周期决定的格位。双端实测时，先取本格可见保护与双端投影的
并集跨度和栅格目标的较大值，在原窗口内尽量保持原中心。

**没有推算周期时的独立宽度复核**。`measured_transport.py` 在实测高度复核后检查同一通道的
原生或共同高度提案。整组须通过原预算，各邻接均为按序登记的分隔。仅使用两端均为独立相位
锚点、同一参考测线、成员和物理直线域完整的照片。按格排除已调整或借用胶片外缘的照片，
排除仅供验证的角色。优先用一张不相邻的完整照片，四端的观测和关联组互异。
全部合格格位实测的宽度区间须与模板、过片拟合及已获权的共同 W 有非空交集。

若无此互证格，内部格可逐端用另一道分隔外的完整照片互证。前后两格均须满足上述完整实测条件，
两格的全部观测和关联组互异，六端位于同一参考测线。本格起端与后格两端、本格末端与前格两端
各自的观测和关联组必须互异。两道分隔各有严格正的实测间隙，面对的原始边标识按序匹配，
且各自关联同一道分隔带。两道带与六端的八个标识互异。同一分隔带上的两面只用来核对邻接，
不能互证宽度。两处间隙无需相等。`flanking_separator_ids` 保存按格序排列的两道带，
`peer_ordinal` 记录前一格，后一格紧接本格。`anchor_ids` 依次记录本格、前格和后格两端。

交集只检验相容性。取标定值和上述模型宽度上界中的最大值 D。按源坐标排序，两端的完整位置
及在原窗口两条短边处的联合投影包络为 A、B。对原强制保护长轴范围 [l, r]，完整保留
`[min(l, A.min, B.min-D), max(r, B.max, A.max+D)]` 及两端原过渡间隔。无长轴附加保护和截断、
两端仍有空余时才等量减去整像素。此步保持短轴、中心、其他格位与成员权限。
长轴只允许已有一项双端直测的单侧修正。`prior_transport` 保存原始跨度、两端观测、投影、
拟合区间和成员。须从原始分配重放出同一修正窗，两端标识相同，新投影分别包含原投影，
原证明在修正前后的复核中都须成立。周期、接点、片尾、推算端和附加佐证均不得叠用。
仅从修正窗的两端等量扣除，若不能继续收窄则原修正及证据不变。长轴未经调整且没有成对
高度修正时，若不能收窄则按上述两端外界锁定原窗内剩余的可选留白。
`measured_transport` 保存原跨度、两端投影、宽度依据、独立序号、四个或六个观测和全部成员，
内容检查、整源装配和报告校验从原提案重算。格数 N、每端关联组上限 G、成员总数 M、
每成员拟合与证据比较上限 F、投影顶点总数 T，时间 O(N²G+MF+T)，暂存 O(NG+M+单端最大顶点数)。
沿用既有工作量上限，无新增图像读取、候选或拟合。

**局部实测边对与过片余量**。有推算周期时，本格两端均有原生观测，其中有局部精修边的，
须已作为完整格参与 `independent_complete_frames` 的 W 测量。全部成员的角色绑定和宽度证明
须相同。按登记格序另取两张参与该测量的完整照片复核，三对共六端均须在宽度观测清单中，
有联合物理线域，无物理偏移和接续，观测及其全部相关组两两独立。同一分隔的两面不能互证。
只沿用本格双端实测的原窗口内收窄规则，保留全部角点和原位置范围，不叠加终端或推算端收窄。
局部边不升为相位锚点，不改变其他格的过片余量。缺一项即保留原周期。
`measured_transport.corroborating_ordinals` 记录另外两格的序号，从原成员的宽度、边和格序重放。
每格只遍历现有成员绑定、W 观测及关联组，不增加读取或求解。

按源坐标从小到大，将两端的拟合位置和方向区间投影到原短轴中点，得 A、B。两端各自与
共同画幅宽度 W 推得的两倍中心范围取并包络
`[min(2A.min+W,2B.min-W), max(2A.max+W,2B.max-W)]`。仅当窗口两端之和超出该范围，
才将偏宽一侧向最近界限收窄。保持对侧和短轴不变，保留至少 W、原强制保护和双端完整投影，
逐成员重算包含预算。拟合中心只判方向和可减量，不能缩小保护区间。

**沿相同测线复核整张画幅和相邻分隔**。共同高度成片仍由推算周期定宽时，`measured_transport.py`
可从原有双尺度测量账本复核本格两端。只处理已通过整组预算、没有附加保护、专用定位、饱和或其他
成片调整的照片。目标格及相邻格须按各自完整成员表核对同一联合格网、约束标识、原始位置区间、
观测、推算方式和直线证据。仅供验证的角色不得用于收窄。另按序号取首张合格的不相邻完整格，
其两端须为同参考线的独立相位锚点，关联组与本格直接观测分离，实测宽度区间须包含标定 W。

`inferred_contact.py` 从每端完整位置区间取所有相交的原生有向亮度及纹理接面，同一端只接受同一查询。
内侧还须核对邻格的另一面。沿用下文双分隔的三区、测线连续性、片基台阶和间隔核验。
本格两端分别覆盖三区，共有测线也须覆盖三区。每条共有测线分别取两面全部原峰的包络，
由最小与最大距离给出宽度范围。全部测线、画幅容差、原节距拟合的 W、独立完整格和已有合格
测宽范围必须存在共同宽度。这个交集只检验一致性，保护仍按原画幅、拟合与测宽范围的并包络。

保留全部原强制保护、两端完整位置、边线在短轴两端的投影和过渡间隔。各端所有原峰另按
最大未测距离与 4° 倾角外扩并保留过渡间隔。单端推算保留实测端向外推的最大画幅。
在整个原窗触及的像素中，所有同向原峰包括弱峰均限制该侧扣除量。仅能等量扣除两端
整像素，保留纠偏目标和最大画幅，原中心及短轴不动。逐成员、逐格和内容复核仍按最终窗执行。
`ApertureMargin` 记录同片复核格、原边和两端测线标识、原周期和保护范围，重放从完整原测量重建。
每格只查原有成员与测线，无新增图像读取、位置求解或候选。对 P 格、M 份成员、每份 C 项约束、
原登记测量 R 条，单格工作上界为 O(P+M(C+P)+R log R)，临时空间 O(M+C+P+R)。

**推算侧的内部接点**。仅在有推算周期的共同高度方案中，另一端为实测锚点、至少两张其他
照片支持共同宽度推算时，复核与邻格相接的一端。两格分别核对所有成员的原始长轴身份，允许
不同短轴解使用不同显示参考线。按模板最大步距减最小画幅宽度限定检索半径，复用与原端点区间
相交的同一次原生双尺度亮度观测（0.25、0.5 mm）。观测身份不得重复。亮度和纹理变化须与
片基方向一致。至少两个空间分区的同一测线须在两面之间量到不短于局部窗口的片基，且片基
比两侧画面都暗。待核实侧须覆盖三个分区，相邻测线间最多缺一步。每线保留全部同侧物理区间
的包络，在 ±4° 内求共同直线域并投影至短轴两端。须同时保留所有测线范围、原推算区间和
从实测端按完整模板宽度范围外推的区间。只允许收窄推算一侧，另保留原栅格目标下限。
条件不足时不按接点收窄，不新增锚点、不改序号、不参与提案准入。

`measured_transport` 记录原跨度、成员、周期、拟合与保护投影。推算端标识为空，
`contact` 保存两面原始观测。普通报告和开发验证都从 `sequence_polarity_views.source.measurements`
全部登记查询重建内部接点，禁止由窗口所列的样本或标识反选输入。开发验证另与原始排列输入
逐项核对。缺失原读数时不能建立接点证明。
无新增像素读取或排列求解。每格按成员、绑定组及投影顶点线性核对。接点复核另受原查询数 Q、
登记观测数 R 和测线数 T 限制，含直线域裁剪的时间为 O(Q+R+T²)，额外引用空间为 O(R+T)。

**单端锚点与完整画幅范围**。有推算周期的共同高度成片，若一端是已授权相位锚点、另一端由该锚点
和共同宽度推算，且上述接点及下述两道分隔均未取得定位证明，可独立复核两端等量减少的空间。
本格不得参与完整格测宽，推算端不得是仅供复核的角色。共同宽度须由独立完整格或协调后的直接约束
支持，锚点和所有测宽格的两端均在观测清单中。至少两张完整格逐一重算宽度，每张的完整区间均须包含
共同宽度区间。所有实测端均为同参考线的相位锚点，有物理线域，观测及关联组互相独立。
本格及全部测宽格对所有成员复核同一排列、原联合格网约束、原边和序号。推算端的全位置区间、平移后
的整条线证据及原观测清单须与锚点和共同宽度逐项相符。分格成员选择、外包否决或附近非分隔邻接均不适用。

取全部独立测宽区间与完整模板允许宽度的并包络。从实测端横跨原窗口的完整角点投影向推算端
保留最大宽度，两端各留原过渡间隔 g，并保留全部原强制保护及栅格目标宽度。只可在原框内两端
各减相同整数像素。推算侧从新界限向内 g 到原窗口触及的最外像素单元，复核该格短轴范围内
全部登记的原生双尺度亮度和纹理观测。只要一处同极性片基接面的物理区间触及这段范围，保留原框。
峰中心在外也不能漏掉。没有此类反证本身不提供边界资格。报告的 `measured_transport` 使用
`AnchoredWidthReserve` 保存原跨度、锚点、宽度包络、过渡间隔、全部测宽格和成员身份，复用同一原始
观测账本重放。短轴、两端都靠推算的格位和其余成员原权限不变。测宽格 P、成员 M、每成员约束 C、
排列和关联组规模 B 时，每次最多 O((P+1)M(C+B)+Q+R) 时间、O(P+B+C) 额外空间，不再采样或求解。

**实测分隔和独立完整格复核单端留白**。共同高度方案中，若一端已经登记为直接观测，另一端
从该端按原拟合宽度平移，除上述单端证明外，还可用实测分隔和完整照片核对原周期中的可选空间。
只对原预算合格、长轴由周期决定、没有附加保护或定位否决的照片生效。推算角色不得仅供验证，
逐成员复核原宽度平移后的完整区间、整条直线证据和观测清单。逐照片确定高度时，本格、邻格和
各复核格按自己的完整成员表分别核对同一排列、联合格网、约束标识和逐格原生边，不跨格借成员。

实测端与完整邻格的接面须绑定同一条正间隔分隔及其两侧的原观测。另须有一张完整照片的两端
均独立于本格实测端的全部关联组。每张复核照片两端须为彼此独立、有联合直线域的相位锚点，
共用原参考测线，完整宽度区间须包含成片使用的物理 W。同一分隔的两面始终只代表一个位置。
本格实测端若为已获直接坐标权限的局部精修边，则共同 W 必须已获证明且不依赖本格和该边，
邻格和独立完整格的四端须已参与这份宽度证明。局部精修边仍不授予相位或宽度权限。

沿本格原短轴和邻格原保护的并包络，投影两面的完整位置、方向和联合线域。逐条测线核对
与该线投影相交的原生双尺度亮度和纹理峰。两面及共有测线均须覆盖三区，任一侧相邻测线
最多缺一步。每条共有测线上的片基须比两边更暗。各面纳入全部相交峰的完整物理区间后，
两面之间仍须容纳一个局部测量核。模板宽度、原拟合宽度、已有的共同宽度证明及参与复核的
全部完整格测宽区间取并包络。按实测端全部可能位置保护最大画幅和过渡区，保留所有原始
强制保护和栅格目标，沿用等量整像素收窄。两端待去区域都用完整原峰账本执行上述接面否决。
不得据此补认隐藏边、改变排列、缩小 W 或移动任何邻格。

`AnchoredWidthReserve` 另记录分隔标识和成对复核的全部过渡标识，从原始排列测量重放。
原格数 P，各格有效成员总数 M，格网约束和排列规模 C、B，原查询、观测及测线数 Q、R、T，
实测两面联合线域顶点数 V。每次复核至多 O(M(C+B)+P+Q+R+TV) 时间及 O(P+B+C+R+T+V)
额外空间。每一测线只投影一次，不增加原图采样或排列求解。

**两道分隔之间的推算格**。只处理共同高度方案中已通过原保护检查、仍留有过片周期的内部格。
本格及紧邻两格的全部成员须共用同一排列拟合、独立有效的联合格网和逐项对应的约束标识。
分格选择成员、存在外包否决或附近存在非分隔邻接时均不适用。本格不参与测宽。两邻格的四个
实测锚点须独立于彼此及本格，均来自共同宽度的有效观测。各自完整宽度区间须包含共同宽度区间，
两者取并包络。只读同源证据，禁止用输出窗口推回照片位置。

原图两道分隔分别核对上述双尺度读数。每道分隔两面和成对测线都须覆盖三个分区，最多缺一步。
每条共有测线均须同序、片基更暗、最窄处容得下局部读区。邻格接面沿完整短轴的投影须与原锚点
相容。取最大未测距离（两端空缺与相邻共有测线最大间隔的一半取大），乘 tan(4°) 向上取整，
再加过渡余量。计入上述误差后，两面最靠近的可能位置仍须隔开至少一个局部读区。两道分隔
不得复用过渡标识。保留本格全部原始位置、所有同侧读数（含未配对峰）、实测边投影及强制保护。

有一个实测锚点时，推算侧还须包含该锚点按两邻格宽度包络外推的全部范围，接面拟合须与外推相容。
两个中心预测一致指向偏宽侧时先收窄该侧，再对称减少空余。在这项双分隔证明中，两端均由排列推算时只准对称减少，
不得移动中心。宽度保留栅格目标、物理宽度和邻格宽度上界中的最大值。短轴和两邻格保持原约束，
逐成员复算包含余量，再执行内容与整源安全判断。不能确证时本路径不改窗口，也不授予新边界资格。
`measured_transport.bracket` 保存两组过渡标识、四个锚点和邻格宽度包络。
每格最多另查两道已登记分隔，不追加像素采样或排列求解。设 M 为成员数、C 为联合约束数、
B 为排列证据规模，含三格重放的时间上界为 O(M(C+B)+Q+R+T²)，额外空间为 O(C+B+R+T)。

**推算格一侧的宽分隔**。两端均由排列推算、双分隔证明未成立时，可用一个完整邻格复核
本格单侧的过片空余。只处理共同高度内部格，仍须通过原始周期和全部原保护。禁止分格选成员。
本格和该邻格全部成员须通过上述联合格网与序号核验，无外包否决。本格两端均无借用直线，
原观测清单、推算方式和位置逐成员一致。相邻关系须为正间隔，邻格两端为独立原生相位锚点，
沿本格完整短轴投影后位置分离，间距区间须包含同片物理宽度。

从邻格近端投影的外缘查至本格对应推算坐标向内加上最大节距减最小画幅的距离。查区须覆盖
待去区域接触的每个像素单元。按物理区间相交读取完整原峰账本，沿用双分隔的双尺度明暗、
纹理、成对测线、三个分区、未测距离及倾斜保护。邻格方向的实测峰须与邻边投影相交，
本格方向保留全部可能接面，不按推算位置过滤。若两面之间还有未解释的峰，即使只缺纹理
印证也保留原窗。新读数仅用于限制留白，不改位置推算、画幅、照片归属或准入。

令原窗为 [L,R]，两端完整推算区间为 A、B，本格接面含未测距离与倾斜保护的区间为 F，
g 为原过渡余量。仅当 F 在两端区间之间且越过对应推算区间至少 g 时，才核对偏边方向。
左侧最多减少 F.min+B.min−g−L−R，右侧最多减少 L+R−A.max−F.max−g。仅一侧成立才可
扣除该侧整像素，完整保留 A、B 及两端 g、所有成员强制保护、最大允许画幅和纠偏目标宽度。
对侧及短轴不动，逐成员复算余量，照常通过内容与整源检查。`SeparatedMargin` 保留两枚
邻格锚点、过渡标识、两端原区间和接面。验证从完整排列测量账本重建。每格最多检查两侧，
不重读像素，工作量和空间均在双分隔复核的同阶上限内。

**可见分隔与远端外推**。分隔在短轴中途消失时，整幅原投影、配对区间、未配对原峰及接点仍保留。
仅当原始测线、物理位置区间和斜率上限能精确重建原联合直线域，且没有额外的宽支撑或接续约束时，
才可将可见区域的方向边界分解。必须保留全部联合顶点、拟合位置与全部方向的组合、完整位置与独立
方向误差的组合。后者取原方向拟合及两端残差保护的并集，残差用原定位误差、实际残差和剔除连接
余量后的原位置保护取保守界。只有原物理斜率投影恰好解释的方向端点可以收紧。
`joint_output_bounds` 与原测点一一对应并包含于原投影，只有在有独立扫描范围的可见分隔核验中使用。
其余仍用原范围。预付 `8192+512(ST+Σn²)` 次、`4096+512T` 字节保留及额外
`32768+2048S` 字节临时量，S 为原测线和顶点开销，T 为投影点数，n 为各边原始峰数。

仅在 `TaperedScanProtection` 的完整逐列扫描外缘已经确认、局部细化闭合、备用上下边均为
无条件且各自有独立支撑的直接画面边时，检查备用外推。两边全部测线与本格可能覆盖的列域须
分开超过一个原半核，全部实测区间及完整位置区间再加半核仍须落在扫描带内。备用多边形不得
越过预核列域和短轴源边，须与扫描带有交集。仅超出扫描带外另一个半核的远端外推可受限。
保留首选完整保护、原备用多边形、原预算及长轴全部历史。`distant_cross_ordinals` 在成员核验、
整源准入与报告中按原始数据重算。按角色和原测线总数另计每项 256 次，沿用逐格保留额度。

**逐格复核短轴外推**。逐照片共同 H 的相位已闭合、各格原预算均通过、外缘资格核验没有
读取或复用片材证据时，可用剩余额度复核短轴保护超过该轴目标 Bk 的照片。仅适用于所有格的
保护都在源内、两轴均未超过可接纳跨度、没有外框否决专用成员和分区定位限制的情况。
按短轴跨度从大到小、同宽按原序号核验。每格只接受长轴保护不变且短轴保护严格缩入原区间的
独立证明。并列格分别核验，一格缺证不撤销别格的证明。下一次独立测量超出余额时停止逐格读取。

复用该格完整长轴保护、原测线和已登记长边锚点，按第 8.1 节双侧片材规则读取原始 RGB，
两侧都须连到共同的外部锚点。保留全部成员的角色、尺寸和联合状态，逐成员保护全部可行角点、
原始测线、连续测量、粗细关联和已接续片材测线的完整区间，原测量两端各计半像素。
仅可限制片材外侧的外推，长轴两端不动。原成员重建、共同高度、逐格余量与正式窗口继续逐项核验。
测量或核验失败保留原保护。报告按实测顺序重放，失败读取也计费。
每格原双侧读数另预付 `8192+1024S+256T` 次及一次该格完整共同输出工作，S 为各成员在该格的
联合状态数之和，T 为上述原始和关联测线总数。额外峰值按一格完整成员存储公式及 `512S`
字节计。两项写入读数计划的 `composition_work` 和 `composition_scratch_bytes`，仍受原整源上限约束。

**相邻格已取得双侧外缘时的续测**。外缘资格测量全部结束且整组已通过预算时，可用余额复核
尚未读过或复用过外缘、短轴保护超过同片 H 的 1.06 倍的格。仍须满足上文全部原域和资格要求。
只从已应用的相邻格双侧连通列接续，两侧分别沿用原颜色分类，无需整条扫描背景同色。
按高度降序、同高按序号核对，优先前邻格。成片补测不能再向其他格传递。

按允许的最大 W 保护跨度减原长轴保护宽度向上取整，再加两面较大的原过渡核，向两端各扩这么多
像素。整个范围须在源内。按第 8 节的原色接续合同保留所有异色像素及过渡区，逐列核对两侧
连通性。预付原严格接续的测量量和上文全部成员重建费用。以 `height_continuation` 记录原短轴
区间与重建预留，按下文相同的逐侧规则收窄。原图复核从初始双侧前沿逐次重放全部接合列
与分类掩码。失败读数仍计费，不改变资格或其他照片。

**沿已确认的双侧片材复核整段高度**。逐格读取因余额停止时，`native_strip_height.py` 最多追加一次
连续读数。只处理尚未读取、原保护跨度超过同源实测 H 的 1.06 倍且全部成员都在本格登记的照片。
方向以物理排列轴为准。首份已采用的双侧读数必须在两端都有登记锚点，全部参考区的原始 RGB
完全相同且各通道不低于 65535−一个原生码。在两侧各自最后一次有符号过渡之后 2g 处，宽 g 的
测带必须在两个锚点都属于原先连通的片材，g 为原测量核宽。任何一侧缺证均不能接续。

用同片实测 W 的保护上限减本格长轴保护跨度，向两端各外扩这么多距离及 g，连同相交像素、
原锚点范围与其间整段原图一起读取。越出原图的格不使用该路径。每列两侧测带的每个原像素
各通道须比外缘至少低两个原生码。逐格保留各列从扫描外缘起首次任一通道不相等的像素及其
外侧 g 像素，单列变化也不能忽略。共同测带只定位片材，不提供照片边、序号或新资格。
重建保留前述逐成员原始读数、直接边、所有可行角点和既有预算。必须两侧均有缩入余地，
且跨度不低于同源 H。以 `prior_strip_normal_px` 恢复原中心，先等量收窄到较早触及的保护边或
纠偏取整目标。若每个成员标准画面和完整可行域的短轴包围框中心都指向同一侧，且没有否决定位
成员或短轴附加限制，可仅在已确认的多余背景一侧继续收窄。取该侧距保护边的空间、离最近
中心距离的两倍和超出纠偏取整目标的高度三者最小值，向下取整。`strip_balance_px` 正数收低侧，
负数收高侧，零保持原中心。复用各成员的原顶点，按原方向重算中心与两侧范围，不把省下的高度
加到原有宽度上。仍须通过逐格余量、内容否决和整源判断。

设连续宽度为 L，两侧测带起点深度为 d、e，候选格数为 n。除逐格重建总工作和单格最大暂存外，
另预付 L×[10(d+e)+32g+256] 次及 65536+L×[8max(d,e)+32g+256]+2048n 字节。
保留量按 8192+2048n+16L 字节计。检查不足不开始，断带等失败也记账。报告重建锚点、测线、
完整成员和两轴尺寸，黄金验证从原 TIFF 重测原锚点及整段，逐列核对首次变化和测带。

`width_axis` 与 `sequence_direction` 明确横竖布局及 START/END 归属。单份 native 输出先使用
canonical frame 包围框中心，再把中心限制到能够包含全部可见 mandatory 的区间。
对于轴尺寸 D、可见需求 [a,b]，中心区间为 `[b-D/2, a+D/2]`；无可行区间时仍保留固定尺寸
proposal，该轴保留原 canonical frame 中心，不用不确定性包络中点改写已拟合的位置；完整 mandatory
原样保留，由包含检查产生 `direct_use_budget_exceeded`，不得扩大框或取得输出资格。共同输出没有单一
canonical frame 中心，仍使用完整可见需求中点。若某轴 `D == b-a`，该轴位置唯一，直接复用
两端 a、b，避免中点再加减半跨度引入浮点误差。无容差吸附，另一轴独立处理。
可见需求能够容纳时，再与完整固定窗口位于真实 TIFF 像素单元域内的中心区间
`[D/2−0.5, source_axis_length−0.5−D/2]` 求交。交集非空则在其中保留最接近原首选中心的位置，
避免将可用固定窗口浪费在未记录的源外区域；交集为空则沿用原可见需求中心区间及合法源边截断。
该平移不改变尺寸、拟合、完整 mandatory 或权限，不按内部 lane 裁小需求；共同输出使用同一规则。

实测片带分区先确认各格归属、顺序及保护域。每格可行起点由本格完整保护和真实 TIFF 源域确定，
按可行区间中点均衡留边。边框中的片基、扫描背景和邻照同等对待，邻照占比只供内部观察，
不参与排序、定位或批准。用于建立照片归属的实测分隔、独立光学分区条件和内容否决仍须成立。

**整条片材外缘的逐格复核**。已核实四边扫描背景、独立宽高和完整序号的正向单通道，
可在内侧成对分隔、保留中间格、末段共享分隔、完整轮廓和已证实片尾横截面的短片带测量中
复用逐列首次离开背景的深度。短片带仅在入口与实测片尾之间核对连续色带方向，逐格保护仍计入
扩展读区内越过片尾的全部原始列。跨出连续区的读数不提供单侧收窄方向。
初始提案、原始成员、整条扫描界限与竞争资格不变。按格取能容纳物理区间的全部允许宽度的并集，
包含恰触半像素的两列，再向两端各扩 `ceil(B tan 4°)+g`。B 为短轴像素数，g 为原测量过渡间隔。
保留分隔两面的完整支持。未闭合的相邻格合并读区，保留的中间格与前后格共用读区。
实际长轴位置含上述扩展须落在读区内。两侧各取全区最早变化，保留单点偏离和 g 像素过渡。

对已核实不透明片头或扫描开口的连续片带，整条最浅切点仍用于原序号、宽高和竞争证明。
逐格复用双侧连通切点及逐列原色前缀。扩展读区必须完整落在双侧共同连续的单元及逐列实测区内。
两侧分别取所有相交单元最浅切点和所有列最短前缀的较小值，再向外保留 g。只触及部分的单元
也全计。普通见证、未分配接触点可能触及的各格和已确认纹理都进入本格保护。原始成员和另一种
边界解释仍须完整保留。只等量收窄，任一侧缺测的格沿用原窗，不影响其它格。

用户格数包含空白片头时，先按全片高度验证原分区、独立实测宽高和全部有效解释。在原逐列
前缀和两道连续切点上合并前两格的检查区，排除两端可能只剩一条边线的单元。首格、与它
共用接面的第二格及末格保留整片保护。其余格仅用完整受测区，保留全部原色见证、每个成员
扩张前的保护及标准和可行轮廓。主选和竞争边对的原峰、粗测及连续性约束按实测位置保留给
所有可能覆盖它的检查区，无归属时全片保留。局部边线不授予整片外推权限。只等量收窄，
不能改变照片顺序、空白格、共同标定或长轴范围。

在原有序号检查中同步合并每格的全部画面证据，包括共享格、未分配的接触点和正反向场景链。
同时保留每个有效成员的原始保护、实际轮廓和另一种边界解释。已证明局部备选在扫描背景内、
且无全片外推资格的末段路径，按实测位置把主选与备选的全部峰区间留给每个可能覆盖它的格。
无归属的峰保留给整条。短轴复核只从原窗口短轴两端扣掉以上范围外的整像素，不改长轴、原图权限、
照片顺序或附加保护。存在推算周期、独立短轴限制、饱和、另一种成片调整或原始保护无法重建时不收窄。
短轴下限同时满足原物理高度上限和纠偏目标。长轴小于纠偏目标时还须保留原定成片面积。

通常两侧等量收窄。完整轮廓路径可复用已与各分隔连接的两条连续片材边线。仅当本格扩展读区
全部位于两边共同连续的区间内，每列两侧都在读深内测到首次变化和连续色带起点时，才核对偏向。
设同一列从两侧向内的首次变化深度为 a、b，连续色带起点深度为 u、v。该列双倍中心范围为
`[B−1+a−v−2g, B−1+u−b+2g]`。逐列取并，不删孤点。每个有效成员另保留原画面轮廓的双倍中心，
以及该成员原保护、轮廓和另一种解释合并后的两端之和向两侧各扩两倍原保护间隔。
所有范围须严格位于原窗口双倍中心同侧，才可从偏宽侧先收窄到最近界限，再等量收窄。
任一成员可否决偏向。只在已确认的背景内操作，不重复计证，不增加原图读取，复用逐列归并预算。

末段共享分隔路径若有唯一完整的双边高度测量，按所有有效成员的直接短轴边方向
范围，把所有实测上、下接面投到本格两端，包含单侧读数和两侧测量余量。对方向区间的两个斜率
端点分别取上下截距之和的全范围。所有成员须有相同的高度比例上限。按原测高的比例换算
过渡间隔 g 和宽核 K。斜率为 s 时，每条接面保留 `g+(floor((K−1)/2)+0.5)|s|` 像素，
覆盖原测线两侧的完整像素单元。沿排列方向探查分隔用的半核继续否决不确定的偏向，但不决定
横向测线可分辨的距离。各列同时测到两侧片材时，以每列两处首次变化位置之和再向外
各扩 2g 复核。仅当两种范围都严格位于原窗口双倍中心的同侧时，才可先从偏宽侧扣除至最近界限，
之后等量收窄。方向只用于选择已证实可去的背景，不授予新边界或位置资格。不得给对侧补边。

末段共享分隔路径的独立首格或末格，若读区仅触及该端、外侧有些列未同时读到两边，
可用垂直于原读数方向的整端逐行背景前缀核对。缺双边的列必须从扫描尽头连续到首个双边列前，
在整端读深内还留 g，之后每列双边齐全，连续不少于允许最小画幅宽度加 2g。
取整端前缀短于缺测列数的所有行，含孤点的行跨度按像素单元计，向两侧各扩 g 后须严格小于
允许最小画幅高度。两种读法的最早变化须在各自读深内一致。该段不能提供完整的双边中心。
其余列按原规则全部取并。该段有单侧读数时，另一侧只能用读深作下界，向不确定方向放宽到
扫描极限，保留对偏移方向的否决。保护和过渡仍使用全区全部列，不因端部缺测而减少。
仅在短轴不长于长轴时复用两端的原始前缀，沿用原整端临时空间中的两组短轴整数。
逐列核对最多再扫描两端各一遍完整短轴前缀及各自读区，包含在下述每格 128 倍访问和临时空间内。

**片头片尾的长轴投影**。内侧两张完整照片已独立定宽、整幅扫描逐列核实两端及过渡、
完整相位全部成员已按原保护通过的 `InteriorScanProtection`，仅在本格未作短轴调整时复核。
首末两条原生边在登记时保留原位置与方向独立组合的全幅投影，另记 `terminal_support`。
后者取位置与斜率联合域在短轴两端的投影、每条原始峰、原位置和原模型区间的并包络，
各计半像素。原始登记、推算、取得资格所用的范围均不缩小。

只在最终窗口外侧核对多余的独立组合外推。按同一成员的全部历史阶段、分区、内侧争议边、
原测量及过渡余量重放。完整保留逐列最早变色处、原过渡保护、所有场景见证、各成员原始强制
保护及标准和可行多边形。仅当每个多边形的中心都指向该侧偏宽，才可向最近中心收窄整像素。
长轴无附加保护，原宽由共同保护决定，收窄后须保留 W、对侧及原短轴位置，且重新求得同一
成片尺寸。缺证、工作超限或预算未过保留原窗。不得由此取得位置权限或改变分隔归属。
原内格登记按 T 条测线多预留 `128(T+1)` 次访问，两端范围计入原角色保留量。
场景见证随原序号核验累计首尾极值。最多八个历史阶段，沿用下文计数，另预付
`4096+64N+(4096+4096P)M+32V` 次与 `16384+2048P` 字节。无新增原图读取或排列求解。

最终 `field_source_footprint` 保留调整前的共同保护。重放从原始读数和成员重建各格范围，
对实际窗口复算共同及逐成员余量、内容否决和原有两级 Gate，保留提案不得借用成片调整。

长轴 L、格数 P，逐列归并预付 `8192+128P(L+16)` 次访问，合并连通单元另计 `64P(L+16)` 次。保留
`4096+1024P+C` 字节，临时另计 `16384+64L+512P` 字节，`C=65536+64L+4096P`。
序号证据边界随原检查同步累积，不二次遍历。完整相位扣除原序号和预算后，历史成员 N、有效成员 M、
原保护与轮廓及成员保护顶点 V、原峰数 R、去重峰数 U、高度测线和光谱条数加每次尝试 P 的总和 A，
逐格成片复用原排列选择时按原顺序保留的有效成员，重核完整成员键，不再扫描已排除的历史解释。
最多再用 `4096+64M+512P+256PM+16V+16R+64A+16PU` 次，末段共享分隔另计 `32M+64P` 次，
工作区 `16384+4096P+2048PM+128V+256(R+A)` 字节不得超过 C。按阶段先核对余额，缺额保留原窗口。
保留空白片头时，V 另计可行轮廓顶点。原色见证数 J、全体短轴峰数 T，另在同一余额内预留
`64J+1024M+(128+32P)T` 次和 `4096P+1024M+256T` 字节。逐列合并沿用连通单元费用，不新增原图读取。

**完整短轴内的扫描背景**。单通道至少两格已独立取得整条短轴覆盖，且每格所有有效成员都有
`raster_axis_long_start_px` 时，才可区分片材与连到扫描外缘的背景。各格须使用同一原图全域、
同一物理尺寸，长轴请求未截短，原保护和可见窗口覆盖完整短轴。附加短轴保护、仅有否决权的
定位依据、另一次首尾调整或其他输出补救均不适用。保留原始成员、完整短轴提案和源外记录。

设原图沿排列方向长 L、横跨胶片长 B，物理照片高度 H，读取深度 `D=ceil(B−H)`。
用原高度比例上限换算过渡间隔 g 和局部核 d。原始 RGB16 两端各 g 列全宽必须同色，
每通道距饱和至多一个原生码值，且只有一条纵向外缘整行同色。逐列在 D 内从该侧读到任一
通道首次变化为止，连一个 16 位单位的差异也保留。自变化处向内 g、2g 或 d、d+g 两次
采样的每一通道都低于背景最小通道两个原生码值以上，才计一次片材响应。不同距离不重复计证。
按每格完整长轴窗口向两端各扩 `ceil(B tan 4°)+g`。两端转弯处各 d 列仍限制可移除深度。
其余片材区至少 3d 列，每一列均须有变化，相邻深度差不超过 d，每个 d 列滑窗须过半有响应，
且对侧扫描边分三区分别过半有暗色接触。单独的纯色、高光或无纹理区域不能证明背景。

仅在上述扩展范围内逐格取最短同色段，再留下 g 个像素。不得改变另一侧、长轴、序号和物理 H。
短轴不得短于 H。报告 `raster_exterior` 记录原色、方向、每列深度、五个接触读数与工作额度。
最终窗口的 `raster_source_footprint` 留存原整轴保护。重放时仅以核实的片材范围限制整轴替代保护，
逐一重算每个原始成员和共同窗口的包含余量，并对实际成片执行内容否决与两级 Gate。
开发验证回读原 TIFF，逐列比对整份证据。原始候选和人工参考不能借用成片复核结果。

每源至多读取一次。P 为格数，M 为各格原始成员总数。扣除原测量、Frame、扫描与光学分区读数后，
预留 `8192+12LD+32gB+384L+8192P+512M` 次值访问。保留父证据并计入完整相位峰值后，
新增峰值上界为 `65536+8LD+384L+32gB+16384P+2048M` 字节。无余额不读取，失败也计费。
不增加整图旋转、排列求解或二次成片。

**两侧光学接点连续、背景色随位置变化的整轴保护**。`native_optical_margin.py` 只复核原先
用整条短轴替代保护、且源高度超过同片标定目标 1.06H 的照片。扫描本身不足这一高度时不补边。
须为单通道整源采样，格序已证实、原余量通过、无周期推算、短轴附加限制、源边饱和、否决定位
或端部调整。保留原来各格的长轴尺寸、位置和全部过片证明。只在以下两种完整证据下读取。

- 共同相位必须已有登记的片头片尾、每格画面见证以及每道分隔的两侧光学接点。用首道分隔的双核
  及间隔检查原图，另外每道分隔都须接入同一对连续边线。所有存活成员都须保留整轴投影前的原保护。
- 已解决的原生光学排列必须有原分区、两端实测和同一份逐格保护。复用原彩色测线中位数，
  复算有方向的原接点。片头片尾附加读数只能收紧色域下界和连续深度。再次检查实际窗口的格序范围。

从两端各 g 列全高原像素核对背景，至少一个通道的最小值距白端不超过一个原码值。每侧三色下界
逐通道取各接点下界的最大值。首接点的上界可由这两段外侧实测最大值补足，再加一个原码值封顶。
上下两条边线必须接近两端，留给转弯的长度不超过整幅高度的最大斜移加 g。全长逐列从源边读取，
首次离开色域即停，深度不超过同侧最短已测连续段。按各张原窗口加整幅最大斜移和 g 复核，
保留最早的颜色变化、所有更早的有向接点及间隔 g。不得删除任何成员整轴替代前的保护、标准画面、
可行角点或原始测线区间及其间隔。片带两条边线只证明外部范围，不决定照片身份或画幅高度。

成对测线至少覆盖三区所需的测点数。仅当全部配对深度差同向且超过 2g，先从偏宽侧扣除
不超过最小一致差减 2g 的背景。其余空间只按两侧共同余量等量收窄。总扣除量不超过原高度减去
已预留纠偏和取整的本片目标高度向上取整值。报告保留接点掩码、两端色域、每列前缀、
原整轴保护与两侧整数扣除量 `paired_rail_trim_px`。逐成员复算余量，对实际窗口执行内容否决和
两级 Gate。重放先还原整轴分配与原过片位置，再核对可见保护多边形和成片尺寸。黄金验证从 TIFF
独立重读原接点与所有前缀。原解释和候选不能从输出复核获得任何资格。

额度沿用整轴原池，二者只执行一种。额外值访问上界为原光学轨上界加
`32gB+16LΣD+384L+8192P+2048M+64T`，D 为首接点各侧深度，T 为各成员原横向读数总数。
临时量为原光学轨上界加 `64CΣR+384L+16384P+4096M` 字节，C 为轨格数，R 为每侧原读行数。
缺少完整证据或额度时保留原保护。

**复核扫描背景中的局部变色**。`native_registered_margin.py` 只处理排列已确定、独立合格的单通道
正向方案。原保护因扫描外缘扩张且超过同片实测高度的 1.06 倍时，按原登记的两条连续边线
复核本格。保留外缘扩张前的完整强制保护、可行与标准轮廓，以及主选和竞争短轴边的全部原峰和
过渡余量。沿排列方向取实际窗口并计入恰触的像素，两端各扩 `ceil(B tan 4°)+g`。整个读区
双侧均须有原连通接点，遇到下述胶片转角时另查整段终止区。遇到截断、独立短轴限制、
推算周期、测量范围不足或不能重建原保护时不收窄。

复用原双尺度切点掩码或三线中值。对早于连通接点的有符号变化，只有其后、接点前有两个
连续且不重叠的 g 像素窗口，三个通道的后窗均值均比前窗高一个原码以上，才可排除该处单向
变化的解释。其余较早的切点限制整单元。回升本身不给出裁切许可。

若单元内最早未排除的切点挡住本格目标，且距连通接点 d 至少 2g，可在该单元全部原列复核。
各侧分别合并重合请求，候选单元多于读区数 P 时该侧不追加复核。逐列从最外可测处重算双尺度
有符号变化。所有列须在 `[d,d+g]` 的同一深度直接命中原有连通分量。每个较早的逐列变化都须在
本列、该变化之后到 d 之前满足上述双窗三通道回升，未通过的最早变化约束整个单元，含原中值
未显现的变化。原分组自首个未排除切点起，在同一深度无任何原列能复现的变化也继续否决。
保留原否决与复核结果，不把一个单元内重复的深度视为多份独立证据。

逐列从原 TIFF 边缘核对背景色域。复核单元的所有原列及其余前缀不足的原列核对
原连通接点前后 g 内的双尺度有符号接面，外侧全部像素
各通道均须亮于内侧核心。若接面稍深，须在一个局部核内直接命中同一连通分量。取不超过原接点的
已证深度，保留过渡。计划和复核都按侧取全部受检列中可去深度的最小值，单侧为零仍可核验另一侧。
未对齐原像素切点的一侧保持原坐标，另一侧单独计划。先扣除两侧共同可去的整像素。
各单元只计一次成对接点，取两侧深度差的中位数，换算为相对
当前中心的两侧差。只有它与外缘扩张前强制保护的中心同向时，才可从偏宽侧额外扣除整像素。
以两项预测差的较小绝对值、该侧剩余已证深度和本格剩余超额三者为限，止于 1.06H 或更宽的
必要保护。先保留原否决下可做的均衡修正，再按剩余偏差分配复核新增的空间。若发现更早
的变化，两步都以新限制为准。不向对侧补边。按原扫描范围和两端各自的整数差重建尺寸与保护多边形。
长轴位置和宽度、读图权限与原解释均不变。报告保留原保护、原始外缘区间、逐列前缀、
原未排除切点、接面深度、复核后最早限制和共用连通切点。`profiles_hex` 按侧再按列各存五个
小端 uint32，未改变否决时末两项均为零。普通重放检查完整单元、范围和工作上限，重建计划、
成片及预算，黄金从原 TIFF 复测。仍须通过内容否决与整源判断。

在原扫描外缘余额中预留原双轨费用。另记原峰数 T、轨道单元数 C、双侧读取深度之和 D、
读区数 P、含重合部分的总列数 Q、宽核 K、单元步长 S。追加
`64T+512L+128CD+16384P+Q(96D+1024(K+2g+1))+256PSD` 次访问，原双轨临时上限外另计
`768L+8192P+512SD` 字节。超出余额沿用原窗。

**胶片边线在扩展读区内终止**。`native_registered_end.py` 只复核多格中的首格或末格，
原窗长轴两端均在扫描内且没有长轴附加限制。双轨须在同一单元终止，至本格另一端扩展位置
至少两个完整单元连续成对。每个单元按两侧接点各计 g 的误差后，均须与扩张前保护指向
同一偏宽侧。只可收窄该侧，最多取两倍中心偏差的单元中位值与原保护偏差中较小者再减 2g。
仍保留本格原保护、全部实测峰、倾角投影、过渡余量和 1.06H 下限，不从缺测处推算中心。

从原 TIFF 逐列复核该侧。每个完整单元都保留原分组最早未排除的变化和逐列最早变化。
只有整单元每列都实测到同一个连通接点，才可按本列双窗回升证据排除更早的逐列变化。
各列在接点前后 g 内须有接面。最后一个完整单元允许接面向内延迟至短核长度，但三条
原测线仍须在 g 内。直到下一单元的转角终止为止，各列首个接面连续，相邻深度差最多 2g。
转角只允许从已测一端起连续部分列有接面，逐列保留同色前缀和最早接面两者中更短的深度。
其后至 TIFF 边缘须有 g 至 B 列，全高所有像素的三个通道均在两侧已知外界色域内。
任一处存疑保留原边。仍按原权限重算保护、成员预算、内容否决与整源判断。

`profiles_hex` 在常规记录后按首尾顺序追加。每端记录扫描外界的三通道极值、转角单元
逐列前缀与首个接面，以及 N 个完整单元各列的首个接面、邻近接面、分组最早限制、
复核后限制与共用接点。共 Z=6+2S+5SN 个小端 uint32。外界列数 E、该侧读取深度 R，
每端另计 `8192+16EB+256(N+1)SR` 次访问与 `64Z` 字节，计入同一余额。

整条共同高度的外缘复核不替代普通画幅复核。按下述任一方式测量背景后，均须在改动短轴前
以原完整高度重建整组各格的实测画幅、长轴限制和过片修正。即使未读到连续背景，或者仅有
另一格符合收窄条件，也保留这些结果。长轴已按实测收窄的格沿用修正窗，其余格保留原长轴
限制再复核短轴。完整检测、输出与报告重放共用同一计算，原始读区不能随新框变化。

**实测片带外缘与外推保护**。排列已确定、整条共同高度及所有成员已独立合格、各成员都直接
测到包围画面的两条外缘时，可逐列复核外推到扫描背景的部分。限定整源单通道，无推算周期、
逐格成员重建、外缘替代、附加原生接续或另一份照片尺寸证明。原成片先按原登记接点重建。
有过片调整、源边截断、独立短轴限制、终端调整或其他定位修正的格保留原窗。原短轴须恰好
等于共同强制保护，且高于 1.06H、未超过原保护上限。

所有外缘均须贯穿全片、三区支持。至少一组具备独立归属和原始物理直线的上下边须在同一测线
上配对，所有具备该权限的成对读数一致。保留各成员标准和可行多边形。每格实际长轴范围计入
恰触的两列，两端各扩 `ceil(B tan 4°)+g`，保留其中全部原峰、粗测与连续性测量区间及 g。
无归属权限的读数仍可否决收窄。

令 L、B 为原图沿片带及跨片方向的像素数。RGB16 四周各 g 像素必须逐通道恒定一致，
每通道距饱和至多一个原生码。两侧从外向内读到全部原峰最深端向上取整再加 g 的深度 D，
保留每列任一通道的第一次变化，未变记 D+1。每格首末配对测线之间从 D 起的 g 行内，
全部像素各通道都须比背景最小通道低两个原生码以上。按本格实际长轴三等分，每段均须有
同列两侧首变位置同时落在原成对测量区间内。全扩展区最早变化外留 g，孤点仍可否决。
两侧先按共同余量等量减整像素。各段双倍中心偏差中位数与所有成员标准轮廓均同向时，
额外只从较宽侧减，不超过最小一致偏差向零取整再扣 2g。总量不得超过原高度减 1.06H。
重放时先核对原保护和实测前的尺寸，再用同一短轴范围逐成员重算可见保护、余量、
实际内容否决及两级 Gate。原始成员和提案不获得新权限。

`raster_exterior.plan` 记录扩展列、成对原测线和可用量。`profiles_hex` 按小端 uint32 保存
背景三通道及两侧各 L 个首变深度、每个检查区的内侧色带最大值，黄金从原图逐项复读。
设 T 为原峰及附加约束总条数，M 为各格成员数之和，P 为检查区数，C 为各检查区列数之和。
从共同高度原有余额预留 `8192+32gB+L(16ΣD+64g+512)+P(16384+256T)+32gC+8192M` 次访问和
`65536+8gB+L(16max(D)+512)+4096M+1024T(1+P)` 字节。无额度或证据不足时保留原窗。

**两侧都有连续扫描背景的可选留白**。该类只收窄原强制保护以外的空余。
单通道全部有效成员须使用照片开口，原始采样权限为整源，原余量已通过。不得含整短轴替代保护、
短轴附加限制、推算周期、仅有否决权的定位依据、源边饱和或首尾调整。所有窗口中心到扫描中心的偏移都大于 g 且同向，
并且至少一格可能减少一个像素时，才沿偏移方向检查扫描外缘。此偏移只决定搜索侧。

两类已取得独立资格的父方案可以使用本检查。

- 完整相位竞争由原生片基分区确认照片序号与尺寸，各序号场景检查同时累计本格全部原图见证的
  短轴范围。每格还须通过下述对侧三区检查。
- 已确认排列的整条共同高度方案须有完整成员、原高度权限和各自直接实测的两侧照片开口，
  不含逐格重建、额外尺寸证明或外缘替代。先重建登记接点和实际长轴成片，已按过片测量调整的
  格子保留原窗，其余格逐一保护各成员的标准与可行多边形，扩展读区内所有实测位置区间再向外
  保留 g。两侧都要有实测位置。对侧裁框可能仍在背景内，须逐列通过下述双边片材连续性复核。

整幅四边须有同一种接近饱和的原始 RGB16，片头片尾各 g 列全宽同色。横跨胶片的读取深度
`D=ceil((B−H)/2)`。按上述首次变化、双尺度有符号片材接触、逐列连续性和滑窗多数要求，
仅取完整长轴窗口向外含半像素接触列、倾角和 g 的范围。三区对侧复核在本格原窗口
对侧向外取整的像素处进行，多个读区相交时保留最亮响应。报告在 `raster_exterior.plan` 的
`padding_high`、`opposite_probes` 记录方向、纵向区间和每格对侧坐标，缺少一项不得使用。
只扣除本侧已证实且留足 g 的整像素，原 mandatory、所有见证、对侧位置和原 H 不能损失。
原窗口长轴短于纠偏目标时，还需保留原定面积。逐成员复算原保护余量，复查实际窗口的内容否决。
开发验收从原 TIFF 复读，原保护不变，`raster_source_footprint` 与原 mandatory 一致。

连续片材和第一次变色分别测量。额外在原图两侧距外缘 D 的位置向外各读 `K=min(D,2d+g)`，
从第 D 个像素起连续低于背景最小通道两个原生码值以上的全通道像素数按侧、列存入
`rail_runs_hex`。整条共同高度方案、或首次变化深度相邻差超过 d 的完整相位方案，均须在
本格片材区每列两侧各实测至少 g 且小于 K，连续长度相邻差不超过 d，两侧内圈各 g 像素
均在原窗口内。收窄后窗口中心不能越过任何一列实测的片材中线。此检查不能向内移动首次变色，
缺列、读到上限、只有一侧连续或原有符号响应不足均保留原窗。整短轴替代不得使用此检查。
开发报告从父方案复算成片并重放实际内容否决，转人工不得向整源提供被否决的窗口。

此读法每源至多一次，与整短轴读法互斥。原始三通道一次比较生成单字节掩码，每列只整理一次，
查找首个异色像素并回查该位置。释放该掩码后再逐侧检查片材连续段。只转置或反向排列掩码，
不旋转 RGB。设各格扩展读区长度总和为 R，整条共同高度各成员直接测线总数为 T，其他方案
的 T 为零。上述工作量中的 `12LD` 改为 `8LD+16R+16LK+64PT`。整条共同高度另计原父方案
存活字节，额外读区沿用原工作区峰值上界。未获原预算时不读取。

**两道分隔之间的扫描背景**。短曝光或条纹宽度路径中，完整相位、共同画幅和各格原预算已通过，
所有分隔的实测外缘都落在对应的相邻分区之间，才可沿用 `raster_exterior` 额度按格复核。
与上述整轴和整条前缀读取互斥。原始场景核验同时保存各格所有见证的短轴范围，条纹路径另合并
所有确认的场景格。首尾格不动。存在无归属内容、分区或轴权限不符、其它成片调整时不启用。
本格有短轴附加保护、源边截断或饱和时跳过。两处分隔的外缘中心各计两侧测量误差，须同指
一侧偏宽。扫描中心不决定偏边方向。

沿排列方向包含本格原窗口触及的所有像素单元，向外各扩 `ceil(B tan 4°)+g`，并覆盖两个分隔接点。
短轴按两接点同侧的实测深度范围向两端各扩一个局部核 d 和一个过渡间隔 g。偏宽侧再向外包含
原窗口起始像素单元和 g。每列从外向内取偏宽侧连续同色段，在最早变化向内 g、2g 或 d、d+g
处须有连续两次三通道变暗。对侧从内向外取连续暗带起点。两侧实测位置必须分别回接两道分隔的
原始精确读数。背景带和对侧片材各须连续至少 g，逐列相邻变化不超过 d，读区耗尽或任一列
无法保留 H 都阻断本格调整。两侧以外缘为零向片内计深度 a、b，宽侧统一放在低端。低端收窄量
至多为各列 `B−1+a−b−2g` 的最小值减原窗双倍中心。只可去掉连续接回原扫描背景的整像素，
保留全区最早变色处和 g、原始强制保护、全部场景见证、H 和原有面积约束。对侧及长轴不动。
按整格和原始成员复算余量，重放最终内容否决。开发验证逐列对照原 TIFF。

设 P 为格数，M 为各格原始成员总数，T 为全部读区列数之和，A 为两侧读区像素数之和，
D 为最大单侧读区像素数。预付 `8192+10A+384T+8192P+512M` 次值访问和
`65536+8D+384T+16384P+2048M` 字节，失败读数也计费。沿用原相位的序号检查额度，
不重算排列、不新增候选。报告 `AnchoredMarginPlan` 绑定原接点、方向和各段读区，
`profiles_hex` 按格和原列顺序记录两侧位置及四个亮度读数。

**扫描尽头的单侧留白**。`native_terminal_balance.py` 复用 V5 已登记的原图亮度台阶、
梯度、原生 RGB 亮度的双向纹理和直线联合域。沿用 4.2.8 的多特征、局部复核、分隔双面核对和
顺斜边定位方法。同一测线的各特征只算一次。仅限排列已确认的单通道，首格或末格实际贴源边，
内侧可选留白宽于外侧和一个宽材料核，且没有附加保护、饱和或仅有否决权的定位成员时复核。
两侧必须是当前序号登记的同一正间距分隔，三区均有同一测线上的两面相反台阶和一致的片基侧
纹理方向。逐线在原图位置按实测角度核对物理峰，不旋转整图。把两张照片横向范围两端的联合
直线投影、原完整位置区间和同带原峰区间全部纳入保护。只能从实测分隔内部收窄内侧，至少保留
一个宽材料核和外侧已有余量两者中的较大者，长轴不小于物理 W 和推算周期。不得移动源端、加宽
对侧或改变邻格。证据不全时保持原位置。每次至多两道分隔，各自线性遍历原登记带、边、共享峰和
联合顶点，新增原图读取、重采样和排列求解均为零。重算每个成员与整格预算，再做实际窗口
内容否决。报告 `terminal_pair` 保留两条实测边及共有测线的原始记录，重放时核对关系、
尺寸及完整窗口，开发报告另逐个绑定回原测量。原提案不借用这一成片调整。

对已由两张完整照片实测 W、独立确认 H 和全组序号的分区共同输出，若源坐标高端的照片
紧贴扫描尽头，可复用最后一道分隔与片基横截面在所有登记测线上的连接证明。要求没有未归属
分区、没有推算周期或额外保护，前一张的输出与两张定宽照片的实测面都止于横截面之前。
连续片基只能证明两侧分开。它不能取代照片边界，也不能证明源外画面。保留整个末端分区、
分区前一个过渡间隔、各成员原始强制保护、可行域和内侧边完整位置区间。按整像素仅从内侧
扣除空余，中心不得越过任何成员的画面中心，保留物理 W、扫描尽头与两条短轴边。正反排列
均按源坐标核对序号。报告通过 `measured_transport` 中的 `PartitionEndMargin` 重放原窗、
分区和横截面位置。同时把用于定宽的四个原测量面按源顺序分别归还前两个完整分区，逐格保留
各自原区间外端及过渡间隔，最多锁定本格原有空余。所有成员预算、全组原序号见证和实际窗口内容否决仍须通过。

先在完整竞争工作量上限内预留两次原序号及成员预算核对。设 N 为格数，P 为历史成员数，
M 为存活成员数，R 为片基横截面的读取次数，V 为末格共同保护及各成员强制保护、标准与可行域
多边形顶点总数。额外核对至多 `4096+512N+1024M+32(P+R+V)` 次访问，
临时空间 `16384+512N+2048M+64(V+R)` 字节只复用已释放的最大单成员临时额度。
不新增原图读取。预算不足、连接中断或任一成员不支持时维持原窗。

尚未选定输出的整源 primary 可在原三十五份总名额的空位内，额外保留至多一份
`fixed_window_center_review`。它在 Gate 冻结后构造，以原 primary 的完整逐格 mandatory 使用上述
可见需求中点及真实 source 限制，原物理 placement、固定尺寸、方向及原生窗口均保留。
此人工参考保留原始保护。若同一排列另有短轴竞争，可将其标准四角的横向范围作为位置提示，
不代替第二份解释的完整保护或独立预算。有直接量得的整格时，两边均靠推算的终端保留两侧
完整投影。两端都未绑定的内部格以该格可见保护中心为准，优先展示两道实测邻边之间未分配的
范围。缺任一直接邻边时，以本片物理模型允许的一个最大过片周期提供复核范围。提示受原接纳
上限和源长限制，不改变原保护，也不把空隙作为画面尺寸或边界证据。只影响本格的人工参考。
这些额外提示与序号、实际窗口、预算在报告中重放，不获得自动权限。
低层单 parent `CommonOutputFootprint` 只重放窗口与自身预算，不证明竞争集合完整，不产生新的尺寸
authority、ranking features 或自动资格。构造成功但预算失败仍保留整份窗口和失败预算；构造异常不保留正前缀。
设 F 为完整 slot 数，V 为原 mandatory／requested／required／canonical 四类 polygon 顶点总数，
I 为原 parent、lane、输出、authority 和尺寸 source ID 的字符总数，R 为此前全部保留位置数。
先以 `4096+128(F+R+1)` 次访问及 `8192+256(F+R+1)` bytes 预检，再扫描 V/I。
窗口及重放预留为 `4[4096F+256(V+F)max(1,bit_length(V+1))+128F²]+16I` 次访问；
保留量为 `B=16384+8192F+256V+8I`，自身峰为 `B+16384+512(F+R)+256V+32F²` bytes。
原计量、尺寸／成员 Review、全图恢复费用及全部仍活父体进入同一 `128N_source` 和
`10N_source+32MiB` 池；不借后置历史验证的额度。预检拒绝或容量已满不扫描顶点和身份；已开始
构造的全部预留及失败费用保留。新增返回体同时进入后置历史验证的内存准入，普通／开发报告独立
绑定原 primary、完整 slot、原保护和实际资源前缀；此提案以 `window_center_review` 单独比较，不替换旧结果。

`DirectUseBudgetAssessment` 只证明内容包含。每边保存从固定窗口中心到可见 mandatory
最远点的非负 `required_extent_px`、该轴固定半尺寸 `available_extent_px` 和 `within_limit`。
比较只吸收 `1e-8 px` 浮点误差；四边全部成立才是 supported。Mandatory 仅与完整真实 TIFF
像素单元域求交，绝不能先按内部 lane 裁小。实际相对照片边界外扩多少不再作为逐侧上限；
框内定位偏移不额外处罚。Source/lane 权限、直接反证、内容 veto 与其它 Gate 仍各自独立。

`BoundaryProtectionFact` 只保留 measurement expansion、local residual 和 mandatory required
expansion 三项物理诊断，不以它们动态生成输出尺寸。Contact/Overlap 的关系与角色证明仍在
原 topology owner 中完成；固定留边不能代替关系证明。

Enclosing support 本身只证明真实 aperture 位于两条 support 之间，不能证明 fixed `H` 的 aperture 居中。
唯一 pair 已被选定后，`EnclosingSupportApertureAuthority` 可以用黄金集校准的相关先验收窄剩余中心偏移：

```text
center_offset_ratio = (gold_aperture_center - support_midpoint) / H
```

当前 v30 calibration 按完整 development cohort 纳入原 phase 已 resolved、Cross 原竞争独立 resolved、
winner 为 `unique_enclosing_support`、无 runner-up，且黄金 top/bottom 均为 `directly_visible` 的 source。
观测必须精确对应原 phase best 与 Cross best 的唯一未分照片 native placement；不能选取共同输出
成员或借用输出尺寸。后续采用 native 或共同输出不改变该原始测量资格，也不按最终批准或预算筛选。
按相同资格登记 8 个来源（135 三源、120-66 五源），包括同照片实测闭合后的 S075、片带分区闭合后的 S045，
以及不透光引片分区闭合后的 S076。
同源 count 先取中位数，再对 source hull 以 `0.001H` 向外量化，得到 `[-0.023H, +0.006H]`。
该先验只用于唯一已选 support，不适用于共同包络；有限 development 支持尚不证明 sealed 或未见来源泛化。Calibration
同时绑定 development cohort SHA、eligibility revision 和精确 observation-set SHA；source 数量相同但成员、
观测值或 detector 权限变化时同样视为 calibration drift。该 authority
为 rank 0 correlated inference：不把 support 变成 direct aperture、不增加 constraint rank、不参与 pair 或
placement 选择，也不修改 output polygon。每个 `JointFrameState` 将该区间与当前 support 可容纳的物理中心
区间求交；无交集产生 typed `enclosing_support_aperture_center_conflict`。Calibration 不可用时仍保留原有
完整物理区间，不能静默假设居中。

`EnclosingSupportApertureRisk` 保存 calibration identity/state、实际中心偏移区间、canonical `H`、最大中心
平移、top/bottom 最坏 expansion 与可行状态数。风险核算对每个可行状态复用同一个实际 requested 固定框；
该状态的 aperture 位置和方向共同核算，不把互斥状态的极值相加，也不挑选最有利中心。
这些距离只作物理诊断，不构成逐侧外扩预算，也不改变固定窗口。

Support 的共享斜率属于同一个 `JointFrameState`，已经进入该状态的 boundary line 与联合 footprint。
完整状态保留 `(top, bottom, slope)` 三维可行集合；不能只投影两个位置后保留任意一个斜率解。
两侧各自在 native 位置、共同方向与自身完整 retained raw 区间加既有 straight residual 内裁出完整直线参数多边形，
合并全部斜率断点，先按每断点四种组合检查原 64 次计算上限。共同斜率域端点保留全部组合；
内部断点只保留至少一侧位置是该侧多边形顶点的组合。两侧都处于边内部的组合是同一对仿射边
两端组合的凸组合，不是三维极点；删除它们不改变完整可行域，不使用 epsilon 合并邻近斜率或短边。
每个 placement 只计算一次，再仿射平移到各 Frame 的 reference；原 32 个保留状态上限不变，
真实顶点仍超界时保持不可用。完整积顶点的输出与风险覆盖依据本节后文的分别凸性证明。
`EnclosingSupportPair` 分别保存两侧 trace/interval 数组，逐侧与 direct binding 完全相等；共同支撑数
仍为两侧 intersection。Straight residual 按完整本侧 raw 与原生中心重算，不能因方向收紧直接删除。
每侧 N 个 raw interval 的半平面裁剪为 `O(N²)` 工作、`O(N)` 临时空间，不新增 TIFF query。
Enclosing 风险距离使用短轴坐标单位，与 source-axis H 一致；法向距离除以对应短轴法向分量，避免
归一化造成区间内部最大风险遗漏。完整物理包络与风险诊断均保留完整三维顶点。
外框与 aperture 共用第 10 节的有界保护闭合及原始端点准入账本。外框先以完整状态的实际支撑高度建立
跨轴保护范围；同一斜率造成的角点位移只进入范围上界，不重复加到上下边保护。方向剩余项只在原实测
trace 域外计算。Mandatory 纳入新进入物理保护范围的 raw 端点，最多原端点数加一次检查；
风险诊断读取同一份物理保护与实际固定 requested，不另算较窄保护范围。
准入闭合后，冻结共同 `dx/dy`、全部状态的 START/END 总保护和共享 raw departure。报告和风险上界
保留每状态实际长轴端点与原 frame span 合并范围内的最大方向差。四角分别按所在的实际保护端点
计算域外方向差，保留同一侧完整 raw 和像素保护。不能按新范围撤回旧 raw 或再缩短长轴。各角点
仍在旧共同 `span±dx` 内，原长轴保护充分。外框每格每成员增加 64 加每状态 48 个逻辑操作上界，
不增加状态、像素查询、求解或闭合轮次。

当前投影是 sequence 顶点与 `(top, bottom, m)` 支撑顶点的完整笛卡尔积；长轴保护只依赖 sequence
变量 `q`，实际左端 `L(q)` 凹、右端 `U(q)` 凸。记实测域 `[l,u]`、observed slope `[a-,a+]`、
正部 `v+=max(0,v)`，在任意测线 `x` 上 BOTTOM 方向项为 `max((m-a-)+*(l-x)+, (a+-m)+*(x-u)+)`，
TOP 对调两项斜率系数。方向项对 `x` 凸，连接两端外扩后的角点即可覆盖中间全部测线。
固定支撑状态，任意方向的最外投影等于若干仿射函数在 `[L(q),U(q)]` 上的最大值。正斜率项取右端，
负斜率项取左端，因此该最大值对 `q` 凸。固定 `q` 后，端点方向项和共享 raw departure 对支撑变量
也凸。即使 observed 不包含 `m` 或实测域只覆盖一端，完整积顶点的凸包仍覆盖连续内部状态。
逐侧风险使用同状态斜率，`m*x` 在输出与 aperture 距离中抵消，剩余支撑高度余量、固定校准偏移
（或完整物理偏移）与保护量仍分别凸。该证明依赖固定 direction、正 W/H、固定 canonical H
和当前独立投影；不能移用于非积状态集合或非仿射变量 H。
局部 residual 只保留实测 trace 相对这条同状态直线的 outward departure；超出实测 trace 域时，也只传播
`observed_direction - state_slope` 的方向差。不得把绝对斜率再作为 residual 加一次，或用目标 trace 的
水平位置与其它 trace 直接比较。`BoundaryProtectionFact.local_boundary_residual_px` 与
`maximum_same_state_cross_alignment_padding_px` 是这项合同的唯一报告与 Debug 表达。

| enclosing support / aperture-center 状态 | 结果 |
|---|---|
| 合法 support、中心 authority 无矛盾，固定框包含完整可见 mandatory | 继续其它 Gate |
| 中心 calibration 不可用 | 保留完整物理中心范围和 unavailable provenance |
| calibration 与直接 support 的物理中心区间无交集 | `enclosing_support_aperture_center_conflict` |
| 固定框无法包含任一成员的完整可见 mandatory | `direct_use_budget_exceeded` |

`OutputFootprint` 保存三层 source-space polygon：`mandatory_source_footprint` 含联合测量
不确定性、直线 residual 与完整 pixel-center span；`requested_source_footprint` 是固定矩形；
`required_source_footprint` 是源边截断后的实际采样范围。Enclosing 的 same-state alignment padding
与 aperture-center risk 仍保留为独立诊断，不以额外逐侧上限重复阻断。

整数坐标仍表示像素中心，真实 TIFF 的连续可用源域为像素单元域
`[-0.5, width-0.5] × [-0.5, height-0.5]`，不是首末像素中心之间的矩形。
Requested 越过该外缘时，required 明确等于其与该连续源域的交集；不对 requested 或内部照片边界
普遍外扩半像素。`OutputFootprint.source_extent` 绑定实际 canonical TIFF 尺寸，
`sampling_authority_box` 保持非负整数半开索引；`sampling_authority_bounds` 只在真实源侧使用单元边界，
内部 lane 仍保留原中心域限制。typed saturation fact 区分只触及 optional bleed 的
`source_boundary_optional_bleed` 与联合保护也触及边界的 `source_boundary_joint_protection`。两者都保留
完整 requested/mandatory polygon、越界距离和 Debug 虚线，不伪造 TIFF 外内容，也不因不存在的源像素
要求 review。双 lane 的内部边界不是 source boundary：`lane_boundary_optional_bleed` 与
`lane_boundary_joint_protection` 都不得裁小后批准，继续由 Gate 阻断。交集退化、其它 authority 冲突或
包含失败仍进入 review；任何 saturation 都不得静默发生。

Content protection 查询的也是同一个最终 `OutputFootprint`，即固定请求经过合法源边截断后的精确 convex polygon。真实画面位于 nominal frame 之外、但仍
在最终固定窗口内，不构成 veto；只有可靠内容越过最终固定 crop 边界才否决。Content 不能回头
移动边界、选择 runner 或创造 phase。

Decision 后 finalization 才执行并评估 lightweight deskew。`needs_review` 不扫描，记录
`output_not_eligible`；approved observation 不可用时使用 identity 且不降级。`auto` 只在观测角绝对值
至少 `0.03°`、长轴端点位移至少 `clamp(0.0005 × long_extent, 3 px, 12 px)`，并且观测角不超过
`0.35°`、端点位移不超过 `120 px` 时应用。低于下限记录 `rotation_not_needed`；高于小整理上限记录
`rotation_exceeds_cleanup_limit`。跳过 deskew 不改变 `approved_auto`。有效旋转对横向 layout 使用观测
角的反号、纵向 layout 使用同号构造 expanded rotation。每个已经确认安全的 polygon 与 source 使用
同一 affine transform，正式轴对齐 box 由旋转后物理 polygon 的像素单元覆盖 AABB 得到：
每轴下界为 `floor(min+0.5)`，半开上界为 `ceil(max+0.5)`。这使全源恒等采样恰好为 `[0,width) × [0,height)`，
首末像素完整保留，也使亚像素物理边界由对应输出单元覆盖。采样 box 不反向扩大 required，不能先把 polygon
扩成 source AABB，也不能在 deskew 后另裁 W×H。固定合同指原图坐标窗口；最终 TIFF
像素宽高可以因源边截断、旋转 AABB 和整数取整而不同。

旋转后 AABB 的角落可以位于安全 polygon 之外；这些表示性角落允许写黑色 no-data，不是检测缺口，
不得回流 `CandidateGate`。Sampling 仍必须保证 polygon 内的已确认区域完整、输出 extent 有界、
16-bit/ICC/resolution/metadata 保真。

## 11. Gate、report 与 Debug Analysis

Runtime 先生成 proposal，再判断 eligibility，最后才作产品决定：

```text
format/count 有效且固定模板已编译
→ TemplatePlacementProposal：完整 pre-Gate 裁切方案，或 typed unavailable
→ TemplatePlacementCompetition / TemplateSourceSelection：硬事实下的 eligibility 与 runner
→ CandidateGate / DecisionGate：approved_auto 或 needs_review
```

`proposal_generated` 只表示系统已经提出可比较的完整几何；它可以不安全，也不保证 eligible。
`candidate_eligible` 表示该方案没有被当前硬物理与权限合同淘汰；它仍不等于自动批准。只有
`approved_auto` 才能进入 finalization 并写正式 TIFF。证据不足、runner 或预算未闭合通常只能阻止 eligibility
或自动批准，不应反向删除已经形成的 proposal；坐标非法、format/count 无效或根本无法形成完整 footprint
时才保留 typed proposal unavailable。

Source proposal 按 lane 引用已经物化的完整几何。通常保留 canonical primary。primary 无完整 footprint 而
canonical runner 已完整时，引用该 runner 的原 placement ID。Lane 的 primary、runner、原失败与各自
黄金标签保持原身份，每份 retained placement 仍恰好物化一次；conditional proposal 不替代 canonical
runner。任一 lane 无完整方案或共享 source geometry 不可用时，source proposal 仍为 unavailable。
普通 report、Debug 的 proposal 完整性摘要与黄金比较读取这份明确引用；它不选择 winner、不取得
eligibility、不增加投影或预算计算，也不改变 selected-only 输出复用 primary 的合同。

相位有歧义且未选中输出时，`native_divider_review.py` 可用与两侧扫描轨连续相接的完整片基分区
复核这两份提案。每个原画面单元须唯一归属，逐格保留所有单元的外接矩形，横向三区都须有实测内容。
每区取最早的单元止点和最晚的单元起点，三区分别取最大止点和最小起点。沿原图长轴检查同一格同一侧，
若 primary 可见窗口起点不早于前者，或止点不晚于后者，则三区各有至少一个完整单元落在窗外。
按像素单元边缘换算半像素。只有在此情况下，且 runner 逐格覆盖全部单元的完整外接矩形，
整源提案才改引原 runner。二者须为同源同方向同尺寸、无饱和、逐格预算通过的完整方案，按实际
照片顺序检查 TIFF 内的矩形采样范围。任一格缺证即保留原顺序。所有原保护、几何、竞争和资格保持。
Debug 标明整源提案改引 runner，原排列和次选标识不变。此比较仅用于人工检查，不能排除解释或批准输出。

N 格、C 个原场景单元在分区及原角色工作量之外预付 `8192 + 64C + 4096N` 次访问，
保留 `4096 + 1024N` 字节，另用 8192 字节临时空间。复用原单元和两份窗口，不再采样或求解。
普通报告复算分区摘要和整源引用，黄金验证另从原 TIFF 复核分区。报告 schema 为 325。

常规片夹内的候选缺少校准 Grid 相位锚点，且仅保留一份投影失败的排列时，
`template_source_clipped.py` 可核对同轮全部原始记录。须有实测的端部分隔与完整场景分区，
仅一个端格短于物理最小宽度并接到真实 TIFF 外缘。原记录与投影均须通过残差、原图域及相位
权限上限检查，截断同一条未绑定端边。投影的该边完整区间须在源外，端格内侧原边的完整区间
配合最小宽度也须独立得出同一结论。端格内侧、远端外侧及中间照片各需原生相位锚点，合计至少
三个独立证据组。其余坐标须逐格位于相应分区，接触、重叠和冲突的终端保护不能沿用此路径。

只在所有符合条件的记录给出同一个完整投影时保留首份原投影并将原提案移至次选。全部成员、
被去掉的绑定、失败原因和原片夹准入结果保持不变。`calibrated_nominal_grid_at_clipped_terminal`
只用于人工检查。后续按该位置独立核验全片宽度与推断，开发报告按原记录复算两步。
每轮 N 格、M 份记录预付 `1024 + 128N + (256 + 512N)M` 次访问及 `8192 + 2048N` 字节，
沿用端格复核的单轮上限和跨轮工作量。该路径与两份歧义提案的端格排序互斥。

当两套片夹内的排列对邻接关系有歧义时，`template_terminal_sequence.py` 可在核验全片宽度前，
用原图二维纹理复核是否整整错开一格。仅使用完整单条扫描。已登记原图分区、终端保护、填充、
片头反证或完整片门证据时不叠加。两套排列须分别精确对应当前账本中的投影，且同一道实测分隔
的两面在两者中恰好错开一格。另一套排列须来自同轮已有的直接分隔重拟合，保留全部原边，
原记录和投影均满足残差和原图域要求，遵守原相位权限上限。同一未绑定端边可越出真实 TIFF，
原片夹准入失败保持。每张照片沿同侧须有独立原生锚点，证据组不能复用。相邻锚点的完整距离域
须与物理过片范围相交，最小距离大于最大照片宽度。末张按最短宽度也须越出扫描边缘。

以锚点朝缺失一侧的方向为正。每格在锚点最晚位置与最早位置加最小照片宽度之间，按登记测线横向
三等分，每区至少一个完整二维纹理分量，所有父项互异。端格的三个分量都须越过两套原解释的完整
末边域并再隔开一个最大先验间隙。起格之前超过该间隙仍有完整内区分量时停止。无纹理不能排除
空白曝光。原图证据只复核位置，不授予宽高、片夹或自动批准资格。仅唯一符合条件的完整投影
可作为 `direct_separator_at_clipped_terminal` 人工检查提案。原首选移至次选，原两份记录和
复核记录的编号、测线范围及分量身份保存在 `terminal_sequence_review`。普通报告复核分量和完整
竞争账本，开发报告另核对测线、宽度与最终坐标。N 格、M 份原记录、C 个纹理分量，沿用端格复核预算，
预付 `4096 + (256 + 512N)M + (64 + 32N)C` 次访问与 `16384 + 4096N` 字节。失败同样计费。

如果两套排列各把一处不同的间隙解释为接触，且次选无法重拟合，便无法用两份完整投影复核整格错位。
此时改由 `template_contact_gap_review.py` 复核两处接触。按原锚点和接触身份回查同轮账本，
在次选原绑定中仅撤销重复的末边主张，查找与该绑定序列完全一致的唯一已有标定网格投影。
原记录和投影须分别满足残差、片夹、原图域及相位权限，不能依赖截断。除争议两处外，须至少有
一道实测分隔，且其余各处都有实测分隔。原首选未涉争议的锚点保持一致。第一处起边可以使用
已登记的同组原边复核，同组不计作独立支持。用整条片带各边的完整区间、同片共同宽度及各次独立
过片范围检验可行性，沿用端格复核的宽度传播。该区间只用于定位复核，不能标定输出宽度。

第一处在已登记的两条边上查找原峰。第二处以本格起边与可行宽度定位末边搜索区，保留次格原起边。
只读已有完整测线。每对必须在同一查询的同一测线上，顺行由明转暗再转明，两侧的梯度和色调都需
达到登记阈值，两个内侧均值均低于任一外侧。原峰完整物理区间不接触，中心距离不超过最大物理间隙。
同一测线若有多个合格末边，不给该线计数。两处各须覆盖过半测线，且横向首末两区各至少两条，
两处不得重复计峰。只把通过复核的已有投影列为人工检查首选，原首选保留作次选。保留全部历史解释、
邻接歧义和各自的保护义务。此证据不授权网格、边界、尺寸、排除竞争或自动批准。
`contact_gap_review` 保存三份记录编号、宽度可行域和两组逐线原峰。普通报告核对账本和提案身份，
开发验证另从原测量重放两处边对、宽度传播、最终投影与计费。对 N 格、M 份记录、E 条原边、
P 个过渡、R 条测线及 Q 份查询，预付 `8192 + (128 + 128N)M + 64E + 64P + 256R(N + R + Q)`
次访问和 `65536 + 512(E + M + N) + 4096R` 字节。两类邻接复核互斥，沿用端格工作上限与跨轮计费。

长轴 phase 同样遵守这项分层。`template_phase.py` 中的 `PhaseRetainedProposalBasis` 只记录一份有 absolute
anchor、已形成全部 role 坐标，但尚无 eligibility 的完整 phase proposal。它可以是随后被 local evidence
否决的 pre-local direct/calibrated-Grid fit，也可以是全部有界 fit 都超过 direct residual compatibility
合同时保留的 direct/calibrated-Grid fit。后一种路径只在既有 bounded competition 中确定一份可显示方案
并保留一个离散 runner；它不增加候选、查询或评分层，原 `fixed_template_mismatch` 就是直接反证。
保留动作不得清除原 `PhaseFailureKind`、改回 `RESOLVED`、建立 winner authority，或把该 phase 计入
constraint rank。若短轴也能形成完整几何，`detector.py` 可据此组合 source proposal；若短轴仍不可用，
则只保留轴级 Debug 事实，完整 source proposal 继续 typed unavailable。Normal report 与 Debug 同时显示
retained basis、原 failure 和 runner；`template_alignment.path` 统一为 `retained_phase_proposal`。

| pre-local phase | local / adjacency 结果 | cross | proposal 与资格 |
|---|---|---|---|
| 完整且唯一定位 | 仍 resolved | 任意 | 正常路径，不登记 retained basis |
| 完整且唯一定位 | typed unresolved / conflict | resolved | 保留完整 source proposal；candidate 不可用，进入 Review |
| 完整且唯一定位 | typed unresolved / conflict | unavailable | 只保留 phase proposal；source proposal 不可用 |
| 有 direct absolute anchor 的完整 bounded fit | 全部超过 residual compatibility；`fixed_template_mismatch` | resolved | 保留一份 proposal 与一个 runner；candidate 不可用 |
| 有 direct absolute anchor 的完整 bounded fit | 全部超过 residual compatibility；`fixed_template_mismatch` | unavailable | 只保留 phase proposal；source proposal 不可用 |
| 未形成完整定位 | 任意 | 任意 | 不得虚构 retained proposal |
| producer bound exceeded | 任意 | 任意 | 不得保留或截断 proposal |

短轴 Cross 也必须区分“没有自动使用权限”和“没有可比较几何”。`template_cross.py` 是唯一保留
Cross proposal owner。多个不具最终权限的 direct pair 仍可保留至多一个 proposal 和一个 runner：只在
已经通过固定 H、角色和方向相容检查的 registered pair 中，先取物理最外侧的 TOP 作为低侧锚点，再按
校准 H 偏差、方向相容性与稳定 observation identity 排序同一锚点的 BOTTOM；两侧都保留 native
coordinate。该顺序只生成 Review proposal，不是 score、winner 或 Cross authority；更内侧短局部线继续
作为 runner/counterevidence，不能仅凭偶然平行移动整条片带。

没有 admissible direct pair、但 source 已有校准 H 时，可以从 registered direct TOP/BOTTOM 保留至多两个
single-side fixed-H proposal。已有 pair 全部仅在完整物理范围上相容、统计 H 均与 fixed-H 不相交时，
也可在两份物理权限视图及 enclosing-support 判定完成后，复用相同单侧 recipe 保留人工提案。
新增路径只适用于已有 Review 几何上下文，且失败为离散竞争、独立支撑不足或纵向投影资格不足；
真实外侧反证、尺寸冲突和其它硬拒绝保持。替换前将原展示投影 basis 还原为完整物理 basis，逐值确认
原 best／runner 的完整 fit 仍在 canonical 分组账本；缺组或只有相同 ID 而物理状态不同均不替换。
逐照片物理 scope 没有 Review 上下文，不进入该路径。先检查已登记 line 的实际 trace 是否覆盖每份 retained phase 几何的全部
Frame；有完整覆盖时只在这些 line 中选择，同一角色内先取 role-authorized，再按原物理最外侧顺序。
未获权 line 仍须覆盖至少三个独立高度区域，保留背景侧不足的原事实；coarse enclosing binding 不参与
此优先级。所有入选 line 都须具备原有方向条件。没有完整覆盖 line 时，沿用 role-authorized 优先的原
选择；若没有任何这类角色，也可使用覆盖至少三个独立高度区域、方向有界但背景侧证据不足的 direct
role hypothesis。后者只表示机器在预登记角色走廊中稳定看见一条物理线，不取得 aperture role authority。
若没有 shared strip
direction，只使用该 observation 自己的完整方向区间，不得由模板虚构方向。完全相同的几何去重，整个
Cross competition 仍最多保留两个展示 fit，完整物理分组和有条件提案不变。新增单侧物化在两份权限视图
实际费用合并后预检剩余额度；最多增加两次 fit，几何去重也不退还实际费用。候选缺少自己的统计方向，
或剩余额度不足以容纳完整 recipe 集合时保留原结果，不执行或交付有利前缀；共享方向不能补写统计方向。
新增单侧仍使用原 Review 投影与完整原生保护，不提升角色、source H、winner 或 Gate 权限；
全部工作继续受原 `evaluated_fit_bound` 约束。

`TemplateCrossInput.review_support_domain_groups_px` 只描述 Review 几何上下文：由 Cross 之前已有的
phase best/runner，按同一 native coordinate、固定 W 补边和 Overlap midpoint 规则编译至多两组域。
任一解释无法编译时整组为空；producer bound 时为空。每条 line 必须独立覆盖每组全部 Frame，不能拼接
line、合并两个解释的覆盖、用支撑跨度代替实际 trace，或选择较容易的一组。它只参与上述单侧提案选位，
不能进入局部测量、direct pair、longitudinal projection、source H 校准或 Gate。权限仍只消费原
`longitudinal_support_domain_groups_px`；原 pair 枚举、外侧反证、失败与 winner 状态保持。编译工作为
`O(R)`；选择检查至多两组，每组 R/2 格、每条 line 至多 T 个已登记 trace，为 `O(B × R × T)`，B/T
受原登记上限约束。仍先选至多两个 anchor 再求既有 fit，实际 cache miss 继续计入原 receipt。
Report 回读独立核对两类域与原 phase 的绑定，并重放 retained best/runner 的完整几何、角色身份、依据
及原失败；Review 上下文不能冒充 projection authority。

`CrossRetainedProposalBasis` 分别记录
`outermost_admissible_registered_role_pair`、
`calibrated_height_from_outermost_registered_role` 与
`calibrated_height_from_registered_role_hypothesis`；完整 Review 支撑优先的集合使用
`calibrated_height_from_complete_review_support`，各 fit 仍分别保存自身角色权限。上述依据只说明完整几何
如何被保留；都不把局部线升级为 Cross authority，不增加 constraint rank，不创建 winner，也不改变原
`CrossFailureKind`。Production summary
与 Debug 必须同时显示 retained basis、best/runner 和原失败；placement eligibility 仍要求 Cross
`RESOLVED`，因此这类 proposal 只能进入黄金比较与 Review，不能成为 candidate 或正式输出。

`CrossLineProjectionBasis` 进一步隔离“物理资格包络”和“Review proposal 的具体画法”。Resolved Cross
及任何可进入 eligibility 的 fit 必须使用 `complete_physical_direction`：把直接线的完整物理方向区间传播到
每张 Frame，并检查固定框对完整最坏物理需求的包含。只有已经明确携带 `CrossRetainedProposalBasis` 的 unresolved
best proposal 才使用 `retained_review_statistical_fit`：在保留 native reference coordinate 的同时，以该线
自己的统计拟合方向区间形成一份可比较的具体 Review geometry。完整物理方向区间、原 failure 与 runner
仍完整保存在 evidence/report 中；统计拟合不能取得 Cross authority、constraint rank、candidate、Gate 或
正式输出权限，也不能改变 resolved fit。若没有有界统计拟合方向，就不能声明该 projection basis。

| Cross 状态 | line projection | 权限 |
|---|---|---|
| `RESOLVED` | `complete_physical_direction` | 按完整相关 uncertainty 进入 eligibility 与预算评估 |
| `UNRESOLVED` + retained proposal | `retained_review_statistical_fit` | 只生成黄金比较与 Debug 使用的具体 proposal；原失败继续阻断 eligibility |
| `UNRESOLVED` 且没有 retained basis | 不得使用统计拟合 projection | 不虚构完整 proposal |
| retained proposal 使用 `complete_physical_direction`，或 resolved fit 使用 Review projection | typed model 拒绝 | 两种语义不得混用 |

`CrossHeightProjectionBasis` 对 H 作同样的职责分离。Resolved/eligible Cross 与 retained direct pair 必须
使用 `complete_physical_interval`，把全部 H uncertainty 传播进真实资格与预算。只有由单侧角色结合校准 H
补出 opposite 的 retained unresolved best 可以使用 `retained_review_canonical_height`，以校准 Grid 的
canonical H 画出一份具体、可比较的 Review proposal；完整 `fixed_height_px`、inferred role 的
`full_interval_px`、原 failure 与 runner 仍保留在 evidence/report 中，并继续阻断 eligibility。该画法可以
在 development gold 中暴露向内越线或其它模型误差，不能把完整 H 区间外扩后得到的保守包络冒充默认
proposal，也不能把 canonical H 冒充零不确定性的物理事实。

| Cross 来源 | height projection | 权限 |
|---|---|---|
| resolved/eligible fit | `complete_physical_interval` | 全部相关 H uncertainty 进入资格与预算 |
| retained direct pair | `complete_physical_interval` | 两侧 native coordinate 不被校准 H 改写 |
| retained single-side best | `retained_review_canonical_height` | 只画具体 Review proposal；完整 H 风险仍独立保留 |
| canonical-height projection 离开 retained single-side Review scope | typed model 拒绝 | 不得进入 candidate、Gate 或正式输出 |

| registered Cross 事实 | retained proposal | 原 Cross 结果 |
|---|---|---|
| 多个 fixed-H-compatible、role-authorized direct pair，但没有唯一 authority | 最外侧 admissible TOP 锚定；同锚点先按校准 H、再按方向相容性保留 proposal 与 runner | `non_equivalent_fits` 与 `UNRESOLVED` 不变 |
| role-authorized direct role + shared direction，或该 role 自身有完整方向 | 最外侧 TOP/BOTTOM 各至多一个 | `UNRESOLVED` 与原 typed failure 不变 |
| 没有 role-authorized anchor；direct role hypothesis 覆盖至少三个独立高度区域，且有 shared direction 或自身完整方向 | 最外侧 TOP/BOTTOM hypothesis 各至多一个 | `direct_role_authority_unavailable` 与 `UNRESOLVED` 不变 |
| role hypothesis 只有一至两个独立高度区域，或没有任何有界方向 | 不保留 | 原 typed failure 不变 |
| 多条同角色 direct role | 先取物理最外侧；需要 runner 时再取第二条，全部几何上限仍为 2 | 不按 support、residual 或 score 选 winner |
| direct top/bottom 明确违反校准 H | 不保留 fixed-H proposal | `fixed_height_incompatible` 优先 |
| 存在严格更外侧 direct counterevidence | 不保留 fixed-H proposal | `outward_role_counterevidence` 优先 |
| producer bound exceeded | 不保留 | 原 typed bound failure |

`CandidateGate` 只汇总 typed facts：输入 authority、measurement completeness、producer bounds、
adjacency relation、获准的 selected placement、content、holder fill、source-space 联合 footprint 和 budget；
未来概率层若启用，还包括其 versioned selection assessment 与 abstention facts。Phase、
cross continuity/direction 与 ordinal 的真实失败作为 placement 的 typed root failure 传递，不在已有
complete/selected placement 后重复建立同义 Gate fact。它不读取 deskew observation，不选择 geometry，
也不创建最终文案。

`DecisionGate` 独占 `approved_auto`、`needs_review` 和 final reasons。常见根因包括：

- `no_legal_placement`
- `placement_unresolved`
- `separator_material_conflict`
- `content_protection_conflict`
- `adjacency_relation_unresolved`
- `producer_bound_exceeded`
- `aperture_aspect_ratio_authority_unavailable`
- `aperture_aspect_ratio_physical_prior_conflict`
- `aperture_aspect_ratio_direct_conflict`
- `enclosing_support_aperture_center_conflict`
- `direct_use_budget_exceeded`
- `source_lane_authority_unavailable`

`approved_auto` 是产品风险决定，不是“运行时已经知道真实黄金边界”的数学证明。Runtime 只能根据校准
先验、registered evidence、硬物理合同、剩余不确定性与 OOD 判断风险是否低到可直接使用；真实内容边界
只在开发验收中可知。开发黄金的作用正是暴露当前决定中的危险自动批准：中间开发提交允许暂时出现
`unsafe_approved_auto > 0`，但必须逐项记录样片、错误边界与通用根因，并明确不能发布或正式交付；不得
为了维持表面上的零错误而让 proposal 生成层提前全部 Review。首版 release commit 的硬门槛仍是当前
development nominal 全部安全 `approved_auto`、全部角色 `unsafe_approved_auto = 0`；未来建立 sealed cohort
后适用相同标准。不能用无限外扩换取一个不存在的绝对保证。未来出现一次真实危险自动裁切时，必须保存
原 TIFF、format、count 与 source SHA，由人工建立 reference 后永久进入 development incident regression，
再用通用机制修复；不能只修
当前图片、建立样片规则或把它改成 challenge。Calibration、sealed 与新格式样片随真实使用持续补充，
不作为单次 incident 修复的前置条件。

普通 report 保存输入、holder/count authority、一份 canonical pre-Gate proposal 或 typed unavailable、最终
选择、approved-only OutputFootprint、预算、根因、输出文件和必要 TIFF 事实。Proposal footprint 是开发与
Review 诊断几何，不是 approved sampling geometry，也不写正式照片；report 不保留其它不可达 placement。
Saturation 只记录越界 `authority_side`；每项预算只按 output `geometry_id` 关联，不保留 named-gap 容器。
Report 只保存最终 `deskew_assessment`：是否应用、
观测角、实际旋转或 typed skip reason，不重复保存旁路 observation。
Holder/count/output-slot identity 只在 `photo_geometry` 保存一次；finalization 复用每个
`OutputFootprint` 内的 sampling authority 和 `deskew_assessment` 内的唯一 source transform，不再建立
逐 slot 同义 tuple。`needs_review` 可以暴露明确标注的 pre-Gate proposal，但不暴露 approved sampling
geometry 或 final boxes。每个阻止事实
同时给出最小缺失事实、恢复类别和建议操作。完整 observations、alignment residual、winner/runner、
direct/inferred ledger、content veto 和工作量只属于显式 Debug Analysis 或 verifier。外部 report
validator 位于 `tools/regression/`，不进入用户 standalone。Development 校验逐份重建 separator band
的 typed 合同，用同一材料 classifier 从各区域的 contrast/texture 完整区间核对状态，并核对 band
摘要恰为全部区域的包络；不能信任外部报告中的 `supported` 标签或缩小后的摘要。
Broad 原子与关联、Cross line／family receipt 共用 typed 解码，核对精确字段和数值类型，拒绝布尔值
冒充数值；完整原始成员、数值、权限和资源重放仍由各证据 owner 独立核验。

每条 lane 可另存一份 `independent_phase_review`，含最多三十份完整解释。它属于固定 `review_only` scope，独立于 canonical
competition、alternatives、source proposal、共同 H、selected output 与两级 Gate；普通与 development
报告保存相同的完整记录。黄金原单 placement 集合上限为三十四份，完整共同输出最多一份；单 parent
实测尺寸 Review 及完整原生成员 Review 可借剩余位置，全部 retained 输出总上限仍为三十五。canonical selection 两份与额外 Cross 提案的
边界由第 9 节定义，独立 Review 不占用这些位置。
记录按 `native_endpoint → source_clipped_terminal → intrinsic_refit → projection_input` 排列原前缀；前三类各自
上限为十二、六、十二份。前三类完成后，原三十份总量有空位时，最多追加两份原 projection input 的
独立 Review。追加记录不挤占前三类，不改变 canonical／Gate，也不触发 intrinsic 重拟合。

同一条 lane 内相邻独立 Review 可复用上一次已完成的 Cross 数值结果。仅限无照片域、无纵向域、
无宽高比权限的直接绑定。除 Review 支持域外所有输入字段须相等，域有无及每条有序绑定逐格
覆盖全部域的结果须完全相同，含条件家族。每份仍独立建立实际域、初始尺寸、编号、次选、
输出与预算，按原逻辑上限计费。最多 512 条绑定，两个至多 513 位的覆盖记录和引用在既有
4096 字节固定临时量中。未命中先释放旧结果；输入失败、重拟合、选择或组合结束时清空。
超限结果不复用。独立 Review 不参与自动批准。

当单通道的相位仍有歧义、选择失败、已有完整逐格测量，且原首选仅按宽高比推算一条短边时，
`native_inferred_rim.py` 可为该首选补充强制保护。原首选须是同一逐格集合的外层排列，推算高度只具
Review 权限。每格按原查询、实际边界角色、锚点、格序偏移和共同内部范围取全部登记测线，至少三条。
每条线须完整保留原峰候选。沿推算边向外的最后两个峰须分别由至少三个梯度采样支持，先负后正，
位置区间内部不相交，来源、方向和原始极性分段均可核对。外峰内侧、内峰内侧、外峰外侧的亮度依次
上升，相邻差均超过一个灰阶。外侧原生一致纹理须比两处内侧均低一个量化单位以上。这些同源读数
组成一份保护依据。任一测线缺证，整格不补。该证据没有独立的照片序号、高度或自动输出权限。

原 mandatory 与各内峰完整物理区间及其像素单元取凸包，再用原中心偏好、固定尺寸和采样权限重算
请求框、实际框、保护距离、饱和事实、逐格预算及特征。预算不足时保留失败。两级 Gate 和备选不变。
报告用原首选重建未补测的完整投影，逐格复核所有峰对、保护凸包、裁切和预算。开发验证另对原查询。
设 N 为照片数、T 为原过渡数、G 为原峰组数、R 为查询测线数、V 为原保护顶点总数。原首选资格余额
须可预付 `8192+(96+4×bit_length(T))T+64G+256(N²+R+V)+8192N` 次工作。共用原查询及端点，
保留上限为 `4096+2048(N+R)` 字节，峰值再计 `32768+512(T+G+V)+65536N` 字节和仍在使用的逐格
父级。无新增原图取样、投影求解、排列或输出槽位。报告 schema 为 309。

单通道正向片带在相位有歧义、未选出排列、没有共同输出及整体尺寸恢复时，若原首选使用画面边对，
`native_leader_review.py` 可用从扫描起点开始的原查询和后续分隔复核长轴保护。所有长轴原查询须完整。
跨高度暗带须至少两区支持材料，三区各有一对先降后升的实测过渡。每面同一原查询，原区域、测线组
逐一对应且相互分离，极性有严格多数，亮度变化超过一个灰阶，物理区间内部不相交。片头可跨两个
查询，外侧亮度在纹理误差和一个灰阶内一致，并高于内侧画面。片头内侧须距原图起点不足一格最小
宽度。其余暗带两面须来自同一查询。任何一区缺证都不能用另一区补足。

从唯一片头开始，逐区把起点保留为 `[a,b] ∩ [c−W,d−W]`，与实测起边、末边减去 W 相交，并把
过片距离区间加到两组界上再与下一起边相交。每次都用三区及此前所有格的共同 W，允许各处过片距离
不同。下一道有多个可行分隔时放弃此次补充，无可行分隔时只保留已核实前缀。至少有一道分隔且
第一格实测末边范围超出原请求框时，才将前缀内各面原区间和贡献测线覆盖的完整像素单元并入
原保护凸包。按整条片带原有的固定尺寸逐格重算窗口。长轴优先均分两端余量，短轴沿用原中心偏好，
重算源边饱和、保护距离、实际框、预算和特征。框放不下时保留失败。原测线的反向读数、竞争解释、
空白曝光和格数都保留。此单份关联证据只用于人工检查，不核发边界角色、排序、排除或自动输出资格。

设 Q 为原查询数、B 为原材料带数，N、V 同上。预付 `8192+1024Q+(1024+256N)B+256(N²+V)+16384N`
次操作，复用原材料带和过渡，保留上限 `4096+1024B+8192N+128V` 字节，峰值另计
`32768+1024(B+V)+131072N` 字节、存活逐格父级和已计算的历史全集峰值。普通报告从原排列重建
补充前投影，再核验读数、保护、请求框及预算。逐格记录原保护顶点、身份和原预算，按当时的原预算
复核是否需要逐格测量。全集求解时只计入此前已存在的证据。开发报告另对完整原材料带和原查询。

原分隔序列未形成前缀、没有可用的实测短轴高度时，`native_guarded_leader.py` 可独立核验弯曲的
不透光片头。片头须有连续逐列双尺度接面，覆盖所有原测线并接回同一画面。原分区逐格须有三区
内容，第一道墙两侧、其余墙下一格起点须有贯穿全部测线的片基接面。复核所有同侧原峰、别名、
位置和角度范围。已登记而未能确认的墙面阻断核验。没有登记末边时保护到原分区的最远界加过渡
量，末格保留到 TIFF 边。未归属格保留在所有可能的分区内。以共同 W、各处实际过片区间、
实测起末范围和原内容检查是否存在同一排列；这一检查只否决不相容的建议，不授予实测 W。

在上述分区已闭合的正向扫描中，`native_guarded_terminal_width.py` 可另行核验首格与末格的
完整原生宽度。首格的原生起边须唯一匹配弯曲前沿，原峰逐条与对应列接面相交且三区支持成立。
首格末边和末格起边须各自唯一对应一道不同的贯通分隔，接面覆盖全部原测线。片尾用原始深色带全集，
内部取色仍限于内部供样。外缘须与唯一的同向扫描接面对应，原生负向内边与同带全部原峰关联。
每条原测线都须在内外两面之间留出两个尺度的片基色窗口，画面侧双尺度色差须达到三区多数，
最多缺一条。外侧扫描边只定位片基，量宽使用画面侧原边。

四条边的身份、证据组和原峰须分离。按全部登记边共享的原峰和已登记原峰组求传递闭包，
同时核对每道分隔的伴边与片尾外边。此处只复用连通关系，不分配新的证据编号。
首格起边保留弯曲前沿的完整外包，两对宽度分别与物理范围
相交并检查相容性。共同尺寸核验保留两份完整区间，沿用原外包代表。该证据仅在缺少内部独立宽度时
提供共同 W，不授予内部墙面的角色、历史排除、H 或自动资格。黄金另按原 TIFF 重测前沿、核对片尾
全部 RGB 测线，并按原预算和原次序重测供样区、材料连通及每次接面尝试，核对原图反差和失败记录。
令 I 为登记边、原片基带、前沿列、接面计划及测线总数，P 为计划数，T 为测线数，
F 为片基色平面数，S 为 I、全部原峰引用、片尾测线像素、P×T 和 F 之和。原材料预算先预留
`4096+256I` 次访问和 `8192+512I` 字节，再预留 `8192+512S+256FT` 次访问和
`32768+512S` 字节，其中保留 8192 字节。

首末宽度均成立后，`native_guarded_terminal_height.py` 可用末张的完整起末边界独立核验 H。
在画面末边上界和扫描外缘下界之间取中列，核对与片尾原测线相交的 RGB。两侧各自从最后一道
分隔的扫描接点连到中列同色的有符号外接点，沿用原扫描轨逐格连通检查。只在末张两条完整边
之间测量，向内避开两倍宽核与过渡量之和及横向取样半径。原登记测线沿短轴从每个可行的
扫描接点向内读取三个宽核。原列与局部读区须相符，原列及两个横向尺度的画面侧中位数均须离开
扫描背景。两个尺度须分别在过渡核和局部核内完成片基与画面色差核验。

每个接面前的原列连续片基须通过四连通分量接回所有可行外接点，路径不能借道画面。接面之后的
一个过渡核须逐像素离开原片基色域，或由两个尺度各自逐行确认完整的片基到画面的变化。所有双尺度
切点须连续，保留完整外包，不能只留有直接连接的子集。若原测线至少有一对接点且每处缺口仍有
一个真实接点，在缺线左右各一个原步长内按宽参考半径补测。去重后仍须有成对读数包围原测线两端，
最大间距不超过原步长。全部有效单侧和成对读数共同约束两条物理直线，完整高度区间须落在原先验内。
主测与补测均保留原 RGB、外缘和失败项。普通报告重放，黄金另从原 TIFF 重测。

沿用原分区额度。每侧两端读取按短轴长度 H、片尾共用取样数 S 预付 `4096+256H+32S` 次访问。
外轨与原列沿用既有计费。逐列读区深 D，横向半径 R，局部核 L，过渡宽 G，原色域平面数 F，
两组横向参考平面数之和 P，内部像素数 A 为 `D(2G+1)`。接面核验另预付
`8192+(96+16F)A+64D(P+6L+2R+G)` 次访问，临存
`32768+128D(2R+L+1)+(96+24F)A+32PD` 字节。对 K 个合格切点再预付 `4096+32AK` 次连通检查。
N 条原测线、最大步长 B 时，补测规划上限 M 为 `N(1+2⌊B/R⌋)`，按
`4096+128M×bit_length(M)` 预付。联合拟合对去重后 T 条测线预付 `4096+256T²`，任何必要步骤超界
均不提供 H。证据 `terminal_rim_height` 进入各历史范围及全集的独立尺寸比较。与任一成员的
条件尺寸冲突时阻断共同输出。不能仅凭该高度删除原 Cross 或收小保护范围。

#### 扫描外缘与照片高度的独立核对

报告 schema 329 增加 `terminal_exterior` 和逐成员 `terminal_protection`。仅对已有弯曲片头、两道
不同材料墙、首末原生量宽和末张独立量高的正向序列启用。两份原生宽度先求共同物理范围，再检查
各格起末边、过片距离和全部场景外包能否同时成立。弯曲片头不同横向位置的两处极值可能跨列，
外包只作可行性检查。按横向相同的原图格逐组核对可见跨度，同组共享 W，逐次传播过片范围。
横向分组不得部分重叠，至少一组须同时看见全部照片。缺少内容的格仅保留起末边与过片约束。
原固定 W 代表必须落在每份独立量宽和全部同列约束中，不从交集另选更有利数值。所有原图格的
二维保护照常保留，未分配格对每个可能归属都检查。

长轴沿用原分区、实测起边和弯曲片头。首格额外保留从最早末边按最大物理宽度推回的位置。短轴在
完整长轴读区按列读取两侧连续饱和外域，各通道须距满码不超过一个原生色阶，深度不越过各道
材料墙与扫描外缘接点的保守内限。两个方向都保留过渡保护。仅在已证实的不透光片头前方，前缀不足
两个宽核加过渡宽时，可补读原列。仅单通道离群、颜色属于本源实测扫描背景、周围一个过渡宽内
其余像素全部饱和、全列有符号接点均在原接头深度范围内时，才跨过一个孤点，最迟在下一处异常停止。
原接头、主测列、补测列、补读列和屏蔽区逐像素核对，重复读到的同列 RGB 必须相同。普通报告重放，
黄金另从原 TIFF 重测。

每份存活解释须保持从登记到最终拟合的同一个片尾外缘锚点，其前所有角色均未绑定，且没有独立邻接修正。
原 Cross 必须为唯一直接双边，登记、成员和投影完整，只有局部细化未闭合，且无独立宽高比校准。
两边在末张所有原测线上均须对上各自扫描外接点，全部内接面都在原位置区间和所有扫描切点内侧，
净距超过过渡宽。双侧同时有效的测线须过半且分布于三个区域。只有原双边推导的最小高度仍大于
实测照片高度上界，才证明其量到了扫描外域。原 Cross 及其校准结果完整保存，按本成员校准前的物理
状态和独立内缘重新确定输出 H，原 W 状态保持。原双边的整个保护范围继续约束输出。仅原先无绑定的
Grid 起侧可按实测片头或已归属接面限定推算外扩，保留每格原拟合四角、完整末侧、短轴与原图保护。
各成员仍分别核验准入、Grid、全部几何与预算。完整历史集合共用原固定尺寸和逐格窗口后，继续经过
内容检查及整源 Gate。仅转人工时适用的首选修正不参与共同输出，未选中的原提案可以与实出窗口不同。

以上读取沿用原分区额度。令 N 为照片数、C 为原内容格数、H 为原短轴长度、L 为长轴长度、T 为原测线数，
U 为主测与补测总数加 N+2，A 为 L 乘两侧前缀深度之和。预留
`8192+1024N+512TH+128C(bit_length(C)+N)` 次规划和 `16384+256H(T+1)+1024N+1024C` 字节。
前缀另计 `8192+40A+128L+64UH` 次访问，保留 `K=8192+A+128HT+1024N` 字节，
峰值 `K+128L+8192H+4A+64HU`。D 条补读列、P 个补读像素预付 `256P` 次访问，
保留 `4096+512D+12P` 字节，峰值另加 `256H`。任一必要读数超限均不提供该输出资格。
成员检查在完整历史额度内预付 `8192+256(R+B+N)` 次工作和 `16384+4096N+1024(R+B)` 字节，
R 为两侧原测线及其有符号切点总数，B 为直接双边测线、原登记和两侧求解身份数之和。
另按原共同保护公式累计逐格重建与预算。选择前核对成员与原分区另计 `256M+128C`，M 为历史成员数。

仅在原首格完全未绑定、已有画面超出原请求框、正向校准 Grid 没有独立邻接修正且完整长轴保护
位于源内时使用。原绑定格保留全部原保护。完全未观察的 Grid 格可用已证实的前置片基限定起点
推算的外扩，保留原拟合四角、完整短轴范围、原末端外扩及整格实测范围。首格另保留从最早实测末边
按最大物理宽度推回的起点。按固定尺寸重建人工检查提案，任一格预算失败均沿用原方案。该测量不
改变原排列、历史成员、角色权限、自动选择或人工检查状态。

对 N 格、C 个内容格、L 个曲线接点、P 个接面计划、T 条原测线、A 个别名、R 个关联原峰，
`S=C(N+1)+L`。计划预付 `8192+128S+1024(N+P)` 次访问、`16384+256S+1024(N+P)` 字节，
接面复核预付 `8192+1024(A+PT)+128R` 次访问，保留 `4096+2048N` 字节，峰值另计
`1024A+128R` 字节和计划存活量。普通报告重放分区与调整前后预算，黄金复读原 TIFF。报告 schema 为 314。

单片道整源仍有位置歧义且没有选中输出时，`review_long_window.py` 可复核普通首选与实际次选的
固定窗口。已有独立输出证据、扫描片基尝试、片头或短边复核、全集共同输出或全局尺寸恢复时不叠加。
两份排列须同源、同照片数、同方向、同尺寸且使用相同的 Cross，逐格依序绑定。任何原始保护超出
扫描范围、已有截断、原预算失败或短轴必须移动，均保留原提案。已有可用次选时，逐格取两份完整
保护的凸包，保留原首选的短轴位置，在共同可行区间内选择离原长轴位置最近的起点。首选原来就在
区间内时无需移动。次选无法产生窗口时，仅将首选长轴余量平均分到两端。次选可用但合并失败时
不改用居中。任一格失败均不替换整组。

原生支撑外框按原共同斜率域的完整顶点重算倾斜风险。长轴投影与 Cross 的笛卡尔积保持，原联合状态
数不变。普通报告重放原图域、两份原窗口或次选失败原因、保护和逐格预算，开发报告核对实际竞争身份。
调整只用于人工检查，不能解决序号、赋予成员资格、撤销其他竞争者或触发 TIFF 裁切。连续窗口不先取整，
栅格包围框不能代替保护核验。报告 schema 为 316。

令 N 为格数，V 为两组保护顶点总数。每条外框边若有原生线域，按其顶点数加 4 计，否则按
`4 + 2 × 原测线数` 计，两边之和为 T，普通孔径取零。沿用当前首选余额，整批预付
`8192 + 32768N + 128V(1 + bit_length(V)) + 32T²`，保留 `4096 + 16384N + 128V` 字节，
峰值另含 `131072 + 1024(V + T)` 和已存活的逐格与全集复核材料。该复核不再求解长轴或读原图。

原始解释不会因一次 authority projection 成功而自动获得物理反证。追加来源仅扫描当前 template 的
完整既有 `competition_scopes`，要求该 scope 已完成 projection、未超界且有真实 source domain；
原成员必须 holder/source-domain admitted、raw residual compatible，并至少有一个同 role/observation 的
原 `supported source_wide_edge | aggregate_union` phase anchor。其余原角色、反证及成功／失败 projection
完整保留，不因生成 Review 提案恢复坐标、照片序号、rank、Grid 或自动输出资格。最终 producer 超界或
未执行 projection 时不申请该追加流程；没有源端点资格的原始解释不能冒充 native-endpoint 或源截断类。
选择使用既有 raw `_rank`，同键保留先来者；只按完整 input fit 与 projection 身份去重，不重拟合或合并
相近几何。两个名额且两类均存在时，已取得 projected fit 与未取得 projected fit 的原始输入各保留一份
本类排名首选；只有一类或一个名额时继续保留原始排名前缀。每项只扫描最多两个当前保留项，类型与
排名比较共同计入原 selection 工作，不增加存储、拟合或三十份总量。冻结选择后，已被前三类物化的
相同完整 fit 不重复生成，也不补选更弱候选。该类型划分不证明原输入安全或获权。
原 scope ID 与完整 member 一同保存，外部报告必须回链原账本并复算选择、容量与全部费用；即使没有
新增提案，也保留已执行的 metadata 工作。
Production lane 的 `template_spec` 保存当前完整模板，并与原 `template_id` 引用一致；development 的
同名字段及 phase 当前模板必须逐值相等。历史 scope 可以属于先前模板，不能按首个 scope 推断当前
模板，也不能要求历史模板全部相同来代替当前模板的来源证明。

原生端点记录在既有 phase authority projection 池压缩前单次扫描选出：成功 projection 取其 output fit，失败
取原 input fit 与原失败 projection；首末 Frame 各须至少有一条相同 role/observation identity 的原始
`source_wide_edge | aggregate_union` 正 basis。原几何依据分别为：成功且不带校准 Grid state 的
`direct_native`、成功且带校准 Grid state 的 `calibrated_nominal_grid`、投影已终止的 `failed_input`。
先按成功状态判定；失败输入即使带 Grid state 也只能进入失败组。三组不能互相覆盖，未获权绑定不增加
组别或权限。每组内优先具有 `outer_material_boundary` 的终端事实，再使用原 `_rank`，完整键相同保留
先出现的记录。原 `contradicted` 状态、所有反证与完整联合状态均保留，不授予角色或 Grid 权限。
首 Frame 的 START/END 与末 Frame 的 START/END 构成四个固定角色类；三种依据各保留这四类，共十二类。
每类使用上述键独立保留首个最大值，先按上述依据顺序，再按 START→START、START→END、END→START、END→END。
一份解释可以覆盖同组多类；
只按完整 fit、projection、residual 与端点事实身份去重，几何相近但原投影不同的解释分别保留。
同模板跨 pass 每类只比较 prior/current 两份完整记录；不同模板不携带。所有类均保留原歧义，不挑选自动输出。

源截断记录使用包含额外源域准入的完整既有池及 input/output projection；原生端点池只消费原 holder
准入的记录，二者均不额外生成 seed 或拟合。`PhaseSourceDomain` 须确认至少一条真实
源边截断；原 `supported` 的 `source_wide_edge | aggregate_union` 事实须与有效 fit 中同一
`PHASE_ANCHOR` role/observation 绑定对应，原 direct constraint rank 须可重算且为 1–3。
首 START 与末 END 各按原 rank 1、2、3 构成六个固定类；同时截断可属于两类。每类依次比较 intrinsic
outer terminal、获权 intrinsic phase anchor 的独立 evidence-group 数、原 projection 是否成功与原
`_rank`，相同键保留首条。较完整的直接事实不能只因 calibrated model 投影失败而被较弱的成功投影
替换；unsupported/local binding 与同一 Contact 的双角色不增加独立组。该顺序只决定 Review 诊断，
不重新排序 canonical candidate、不清除失败或取得资格。完整记录按类顺序去重；
每类同时暂存同一规则下最优的另一种邻接 kind 序列，六类首选不被替换。去重后尚有空余时，
按原 selection key 填入这些不同拓扑的完整记录，总数仍至多六份；相同 key 保留先出现者。
拓扑序列仅决定诊断多样性，不证明同类其它 fit 等价或已被排除，完整历史账本保持。
`class_indices` 仍只引用按类顺序排列的首选前缀；尾部补充记录须属于已表示的类、拓扑不同且不优于该类首选。
跨 pass 只携带同模板、同源域的对应类及这些补充解释，仍优先保留各类首选。
Rank 0、仅 local、仅 partial 或仅矛盾事实不能取得该保留资格；
混合记录中的反证与 projection 失败保持，不恢复任何权限。

真实源边截断只说明该解释与 TIFF 外缘的几何关系，不独立证明首末照片的绝对序号；
完整 source-domain 准入、原生坐标权限和数值预算不能互相代替。

原生端点解释的独立 compose 失败后，才可执行一次固定 `intrinsic_refit`：从原完整 ledger 中保留所有
具有 intrinsic basis 的原 `PHASE_ANCHOR` 精确绑定（包括原矛盾状态），其余完整事实只作 validation。
沿用原 template、integer offset、adjacency relations 与 prepared phase authority，使用模板声明的
W/gap/pitch 交集，单次调用原 `_fit_seed`；全部保留绑定均为 required，不枚举子集或重试。
输出须保持精确 role/observation 集合和关系。原 compose 失败、原 projection、全部 validation-only
事实及相对于新 model full interval 的冲突均保存；残差不相容也只作 Review 诊断，不宣称 authority
projection 成功。不具备 intrinsic 或 validation-only 集合、关系依赖退出绑定、拟合失败或身份改变时，
保存 typed failure。每个原生解释至多一次，共至多十二次；源截断类不触发此重拟合。

独立提案用原 frame spec 和 scan-canvas axis scales 新建初始 source W/H，不继承 canonical 校准。
仅消费既有 Cross input 中 `DIRECT` binding；原 fixed H/center 必须等于初始 H，避免重新解释依赖校准 H
的粗测分类。它的 longitudinal authority 域为空，Review 域只来自所选 fit；aspect authority unavailable。
每份完整解释最多运行一次原有界 Cross 数值求解，原记录继续只取 best，保留原 status/failure/receipt。
canonical selection 与 Gate 完成后新建的独立组合，可在原三十份总量内尾部追加至多一份同次完整 Cross 的
runner 输出方案。先为原生端点、源截断、全部潜在 intrinsic 重拟合及两份 projection input 预留原位置；
上界 `min(30,2N+C+2)` 再加一超过三十时不捕获。只取原顺序中首个未超界且确有 runner 的调用，
无论其 best 是否 compose 成功；首个 source 预检拒绝或 runner 构建失败后均不换 parent、不重试。
`cross_choice` 与 `parent_review_index` 区分原 best 和尾部 runner；runner 保留相同原 phase kind、
source、Cross input/best/status/failure/receipt，只用自己的 runner compose、投影、完整保护及全部预算。
它不增加 Cross 调用或 fit，使用独立 placement ID namespace；黄金标签为 `independent_cross_runner`，
不冒充 canonical `cross_runner`。原前缀、intrinsic 触发、projection input 去重和三十五份 retained 总上限保持。
全局共同尺寸恢复前的 early 组合明确不请求该追加，后置流程原样复用该 cache，不重建或增加求解。
普通、development 与黄金使用相同阶段策略；失败仅使独立槽 unavailable，不改变规范路径或自动批准。
Report validator 重放独立 source、Cross 上下文、compose、完整保护和预算；Debug 只读展示并明确标为 Review。

追加 compose 前，在原 source 临时上限内预检完整 late parent 前缀、原全部 Review 保留量、未来 scratch、
runner 输出和 metadata。原完整 Cross 的 `4096+evaluated_fit_count×1024` 预留持续覆盖 runner 存活，
同一份调用不重复相加；intrinsic scratch 至少为原 32 MiB allowance 与原完整输入临时界的较大值。
source 预检拒绝只保存首 parent、plan、完整 context 与真实 metadata 费用，不生成 Review 行或占输出位置；
准入后的失败保留尾部记录并计入原三十／三十五上限。普通报告复用既有 source、base registration、
Frame、qualification 与 common 事实，补存原 measurement/phase/Cross parents 和 phase evaluation ledger；
从完整父项重建 source 预算，不能信任单独声称的 prior peak。重复 scope 按实际 evaluation 次序逐次计费，
development 逐值回链同一次 Prepared，不能从去重 scope 数推导执行次数。
原 registered queries 与 coarse support 只借用引用，不复制 measurement set 或像素。普通报告从同一
holder、source、lane、count 与尺度重编译计划，再由原注册 owner 核对完整 query 几何、顺序、来源、
coverage、像素和 block 费用；按原数组尺寸核验严格内存下界，数据相关 capture 仍由原 typed receipt
保存，不把该下界核验称为重新测量实际峰值。Cross work 必须保持 base membership／coherent 父项，
并与实际 local scope、photo-domain 和已保存的 qualification 事实交叉核对，不能清空可选父项降低预算。
新增 plan 的 metadata 上界为 `3392+64M+128Q` bytes，M 为原 Review 保守数量、Q 为原注册 query 数且
不超过原六十四项上限；实际 receipt 依真实扫描和是否准入计费。十三个父引用、query 引用 tuple 及
Prepared 核验时的临时 tuple 均计入该界，source 预检拒绝也保留已发生的费用。

初始 source W/H 的 `observation_ids` 为空时，其固定尺寸来自未经实测收紧的 format/canvas 状态，
不是新增的独立尺寸测量。独立 Review 与 canonical 即使具有完全相同的 canonical frame，仍须分别
核对各自 source 校准、完整 mandatory 和固定窗口；较大的 Review 窗口通过预算或黄金比较，不证明
canonical 漏传了尺寸事实，也不授权将该尺寸或窗口转授 canonical。

失败的阶段调用计数须与 typed failure 对应；compose 失败须从同一 registered source/Cross/fit 真实重放，
才能触发固定重拟合。Development 保存该重拟合的 prepared phase input，重放核对原 ledger 中全部身份、
源域与完整已登记 sequence measurement sets，再复现固定拟合及 receipt。原 best 与追加 runner 的输出失败
均由同一生产纯几何核逐格重放，核对第一个真实错误的次数、详情和已付费用；不能虚报失败或成功前缀。

Debug Analysis 只读取同一次 runtime facts，不重算几何、不改变决定、不写正式 TIFF。它必须展示：

- theoretical template、role-free observations 与跨高度联合观察的 typed resolution；
- dark/light separator material、逐区域状态、直接角色权限与 material conflict；
- separator connected component 的 edge/band/pair 成员、唯一 role-authority pair、
  `supported | unavailable | contradicted` 与 typed failure；
- 每个直接角色的 coordinate `observation_id`、`evidence_group_id` 与 separator side provenance；
- 每个 bounded phase candidate 的输入权限、projection outcome、保留 rank、退出几何的 binding、重拟合结果与
  terminal failure；
- `partial_height_separator_pair` 角色数、direct aperture domain 条件与对应 typed Gate；
- source W measurement 的 `resolved_placement | retained_ambiguous_proposal | retained_unresolved_proposal` scope、
  `independent_complete_frames | direct_lattice_closure | reconciled_direct_constraints` basis、placement phase/W
  role signature、支持 Frame、全部 retained direct
  constraint 与 observation 数量、W interval、typed failure，及相关推导角色、
  validation-only/counterevidence 局部角色与 observation provenance；另列 W topology assessment 的
  `NOT USED | supported | unavailable | contradicted`、受影响 relation 与 signed-gap interval；
- nominal Grid calibration、精确 absolute anchor role、每个 adjacency 的 coverage/counterevidence、
  measured local delta、direct correction 与最终联合 envelope；
- pre-Gate proposal 的 state、placement identity 与完整 footprint，并与 eligibility、selected output 和
  DecisionGate 终态明确分层；
- 每个 bound role 的 residual 和 normal/measured-relations/unresolved pattern；
- direct 与 inferred 边界；
- best、runner 及真正不同之处；
- `APERTURE_PAIR` 或 `ENCLOSING_SUPPORT_PAIR`；
- aspect calibration identity、`R_raw/R_guarded`、`gW/gH`、W 与推导 H interval、cross 消费状态、
  是否被 Cross 消费和 typed failure；
- selected-only OutputFootprint，以分帧颜色半透明填充最终 required polygon，不另画白色虚线框，
  并显示固定尺寸、完整物理保护和四边内容包含；enclosing support 另显示 calibration state、有效中心偏移区间与
  同状态逐侧风险；
- `DESKEW APPLIED`、`ROTATION NOT NEEDED` 或 typed `DESKEW SKIPPED`；
- 第一个 blocking Gate gap，或全部事实已支持。

完整 phase 竞争成员由 `template_phase_membership.py` 记录在候选生产处：每次有界 fit 的全部
input fit、可选 output fit、完整 projection provenance、残差状态、原 holder 准入、真实源域准入与终端角色、
anchor ceiling 均保留。过滤 holder、按 rank 排序、连续合并和 best/runner 压缩发生在账本之后。
直接矛盾与未获坐标权限的事实可以同时存在；失败 projection 保留完整输入，不凭空补写弱线移除。
移除 provenance 由既有 typed projection owner 校验，账本不复制另一套判据。
早期定位、正常关系与实测关系是不同作用域，后续 pass 本身不是排除前序解释的物理证据。
作用域保存原 template、phase/holder/source domain、关系、ceiling、scale、measurement query IDs、Grid prior
及 topology 输入；确定性 identity 绑定全部记录。只去重完全相同的作用域；实际执行次数与各次记录数另外
累计，重复执行同一作用域不伪造新成员，也不丢失已消耗工作。不同输入／输出／投影来源不得仅按最终 fit 去重。
作用域 factory 由同一构造校验 owner 在完整结构核验后生成一次原完整内容摘要，省去预生成后再重算。
内部构造标记在返回前替换为正式字符串；显式 identity 与 `dataclasses.replace` 仍重算并核对完整内容。
不增加缓存、字段或资源额度，确定性 ID、成员、原始来源和报告内容保持。

`PhaseFitResult.current_competition_scope_id` 保存该结果实际 producer 生成的精确 scope ID，
历史聚合保留当前结果自己的指向，不从 tuple 末尾或通过的 scope 猜测；可为 `null`，有值时必须
唯一登记。普通 lane 与开发 phase 保存相同指针，回读核对完整原账本和两处身份。
这只是来源元数据，不证明当前输入涵盖历史全部解释，也不授予物理反驳、成员资格或 Gate 权限。
开发黄金 record v41 的 `current_phase_scope_gold_diagnostic` 只比较该精确 scope 已生成的实际共同
窗口，并从每个窗口自身的全部 member budgets 汇总预算；预算失败几何仍独立比较，无窗口保持
未评估。缺指针、未请求历史验证时为 `null`，空 producer 保存不可用结果，不借其它历史 scope。
该诊断不进入 retained proposal、排序、candidate、自动批准或 release coverage，summary v43 保持。

原图提供完整分区时，普通运行在 Gate 前核验未解决的多解。Debug Analysis 与 verifier 也可请求完整历史资格诊断。
存在未解决的 plural phase 竞争时，
`template_phase_output.py` 对所有已登记作用域中的成员建立
`complete_recorded_phase_validation`。已失败 projection 与残差不相容成员保留原始失败。仅在下述
“相邻两格内的材料争议”或“首末测宽与整幅保护”的各自条件全部成立时，可另证固定窗口。
原失败本身不授予资格。早期未投影成员从自己的
原 fit 接受已登记原生事实检查，不能因无排名或旧作用域而消失。其它成员逐一从自身 fit 重建一次原生补边、
至多一次晚期 projection、自身 direct/global/nominal/adjacency 权限、独立初始 source W/H 及本成员 source W。
原生坐标全部获权仍不代表缺失 Frame 已有 Grid 状态。若该 fit 尚无 nominal 联合状态、存在完整未观察
Frame，且当前已登记 prior／query 可用，则同一次晚期 projection 必须由原 owner 编译本成员的状态；
保留全部原生绑定、template、integer offset 和原关系，不新增搜索或删除无权 phase anchor。原 producer
作用域及其当时未登记的 prior／query 保持冻结，新结果只证明当前完整输入下的条件状态。
原生补边后的 continuity 若产生尚未消费的独立 separator／Overlap 事实，先用同一固定成员 projection
owner 有界重拟合一次，再重建该成员自身的权限与连续性，随后才测量 W、编译 Cross。原 producer
记录保持冻结；`PhaseMemberAdjacencyPropagation` 保留输入 fit、完整关系分析、projection 与可选输出 fit。
新登记的正间隔改变后续位置时，若直接权限已支持、全体所需锚点恰等于原锚点上限，且这些锚点
本身在新关系下满秩，可用原四轮中的第一轮直接拟合这些原始坐标，再按原半径复核全部锚点。
仅限正间隔和普通间隔组成的序列，不改全片间隔先验。已独立取得全片坐标权限、已绑定到原位置且为
实测分隔必需的局部边，可按原角色和观测身份核对。该边不参与初拟合、锚点匹配或全片独立计数。
模板、integer offset、既有物理关系和全部保留 binding（含 `use`、坐标、完整区间和 line evidence）必须保持。
新测材料连接可合并原证据组。合并须保留全部旧组与原观察，只计一份相关支持。
唯一可移出的 binding 须由同次 typed projection 的完整原输入权限账本认证为 `UNAVAILABLE`，
且不是任何新旧实测关系所必需的端点；复用原 projection owner 的身份校验，不从排名或新拟合反推删除权限。
原成员及被移出的完整原生事实仍保留，新 projection、既有 projection 和晚期 projection 的全部退出角色
共同进入最终 W 反证检查，不能因删除弱线再授予缺失角色。不能改变其它 binding 或将 local 角色升级为
phase anchor。关系缺证、联合状态
不可行或身份变化时记录 `adjacency_propagation_failed`，保留完整原证据，不继续 W／Cross／输出评估。
求解成功本身不授予成员资格，holder、source domain、原 anchor ceiling 与其它缺口仍分别保留。
最终自身 W 状态完成后，`template_native_grid_association.py` 对普通邻接中的实际 native／完整未观察
Grid 端点建立 `NativeGridAssociationProof`。它复用 `template_feasible_geometry.sequence_feasible_system`
的原 phase／pitch／W／local delta／scale 联合约束；原生局部边保留自身 full interval，只有既有 nominal
anchor 或 supported global direct constraint 才能复用对应角色表达式。既有 Grid anchor 的反侧继续消费
该 Grid 自己的 W。其它 native＋W 推导消费同一 W 变量，通常须有本成员获权的 `FrameWidthInference`。
对于完整实测分区的内格，若本侧缺边、同格另一侧原边无条件获权、相邻未观察 Grid 端点有本墙的
单侧界，也可由首末两格独立实测的 W 证明。首末两格的四条原边不得借用该内格原边，两个完整宽度
区间都须包含成员的共同宽度。保留原联合系统的宽度域和单侧界，不以实测交集收窄 W。每个已绑定
原边的完整区间须在对应分区内。记录两份宽度、原边身份和有向墙界，选择前重核源、通道、方向、
首末墙和成员。每成员 R 个角色的输入核查预付 `256+64R`，最终每份历史解释另预留 `256+128D`
复核 D 格的关联。
不能复制两份独立宽度，也不能把 local 角色升级为 anchor。无条件获权的 local native 以原完整区间
作为独立坐标变量；相同 observation 只保留一个变量。完整 native Frame 的两边只接受原 template 物理
W 区间，允许实际 Frame 宽度不同，不强制等于拟合 source W。双方原生边均获权时，已登记实测
separator／Contact／Overlap 的原 signed gap 约束进入同一系统；普通关系不补正 gap 假设。
证明保存全部消耗的边对、物理区间、独立变量身份、Grid 原失败及未获权角色；不从 incident band
或模型正间距创造新的关联。
尚无 nominal 联合状态且没有匹配的获权 global 系统时，仍逐项审计该 fit 原有的 `PHASE_ANCHOR`，
以 `uncompiled_grid_anchor_role_indices` 保存未编译的原锚点，以 `unqualified_grid_anchor_role_indices`
另列其中缺少无条件坐标权限的角色。Local 缺权只进入原生角色账本，不冒充 phase-anchor 缺口。
`nominal_grid_state_missing` 不得掩盖已有原生 anchor 的资格状态；即使全部原锚点获权，未编译状态
仍不授予 Grid 权限，不运行下游 LP。该审计只消费原 binding／direct-role fact，逐角色扫描与至多 R 项
索引继续使用原联合投影的工作及保留量上界，不重放像素跟踪或新增测量。
联合系统消费的全部 nominal／global direct 坐标约束均须有现成的无条件坐标权限；仅有 partial-height
或 outer 条件的锚点在自身 Cross 域闭合前，不得为其它邻接提供物理结论。
扫描端已登记的宽峰若另有下述原图片基内侧接触证明，可单独用于该成员的 nominal Grid 坐标核验。
只接受正向同格数、已编译且身份相符的端部锚点。原始、传播和当前各版均须保留同一
`PHASE_ANCHOR`、原峰组、零偏移直线、代表、拟合及完整位置区间，不能有连接或另组绑定。
原直接角色只有 outer 依据，须对应唯一获权外缘、同一对边和全部三区原峰，无靠 W 排除的冲突。
证明摘要另绑定原角色、原生绑定和实测响应。原直接角色权限不变，不补 W、局部边、拓扑或 Cross。
每成员另计 `256+64(R+O+A+K+J(2+K))`，R 个角色、O 条观察、A 对外缘、K 个版本，
J 为两端接触的测线和联合域顶点总数。

端部锚点通过同一个 W 推导另一侧且邻格完全未观察时，保留原联合投影 G、原模型代表和实测代表。
设 M 为原锚点完整位置区间，D 为其参考测线的连续原图响应，必须有 D ⊆ M。片头将 G 加上
`[M.min−D.max, M.max−D.min]`，片尾加该区间的相反数。新增区间包含零，不能排掉原模型位置。
原模型代表须在 G 内且非负，实测代表须在扩展包络内且非负，扩展包络整体非负才支持关联。
不增设求解变量，不改变 W、角度、原生保护或任一原始读数。

**完全未观察内格的两侧原生锚点**（报告 schema 420）。在两侧均为普通待核邻接、紧邻的
末边和起边均已独立取得三区全幅直接坐标时，核对两个不同观察和证据组、同一组完整测线、
原标定格点的相位锚点身份、模型与原生代表均在各自完整区间 M 内。格点系统本身已将各边
的模型位置约束在 M 内；实际响应和模型允许在 M 内不同。每侧分别把自己的原联合间距 G
加上完整的 M−M，记录 G 和原模型代表。两侧必须同时保留。仍按端部同样的双代表和整包络
条件判定，跨零保持未证。原生变量、秩和求解次数不变。检查与报告复核使用原逐角色上界，
指纹绑定各原测线、支持区计数和依赖 W 的冲突排除记录。

**完整测线被另一侧完全包含时的复核**（报告 schema 425）。两边仍须各自具备以上三区
全幅独立坐标和原相位锚权限。若原测线组不同，较小组须至少四条且每一条都在较大组中，
覆盖较大组的三个空间区和至少一半跨度，在较大组中点两侧各至少两条。按原方向取两边
完整位置域的最近距离，须严格超过模板和该版本拟合的宽度上界及数值保护量。测线按原序
单向核对，任一缺失均不能以插值或挑选局部交集代替。双方所有原测线、完整位置域与模型
均保留，仍必须同时核验两侧的完整 M−M、原联合间距和两个代表值。指纹另绑定直接证据组。

该投影是必要联合约束下的保守包络，不声称包含全部原生变量物理关系的精确集合。两端均已获权且包络
全负时，保存条件反证；跨零只表示未证明，不能宣称真实存在合法 Overlap。任一端未获权时保留来源，
不求解后续几何，`joint_system_feasible=null` 表示未评估，不能写成不可行。两端获权且完整包络非负，
原代表间距也须非负并在包络内，才闭合该条件关联；不从 LP 选择有利代表点，原 Cross 编译仍独立核验。
联合必要系统不可行与求解器异常分别处理，后者抛实际错误。证明绑定本成员的完整数学输入与权限状态，
不闭合的关联显式阻断其输出资格，但不删除历史成员或自动批准另一解释。
`PhaseMemberAdmissionProof` 同时从规范 owner 重放原始及当前 fit 的 holder／source-domain 分类，保留
完整模型位置、原 holder span、原 `0.02 × (W_min + W_max)` slack、真实 source domain 与终端角色。
原始／当前几何摘要另绑定完整模型位置区间、原生 role／observation／evidence-group 绑定及已登记关系身份；
模型坐标相同但原生绑定不同的解释不能共享该证明。摘要逐角色／关系流式计算，不保存第二份 fit。
同一次准入中，若原始与当前确为同一不可变 fit 对象，片夹、源域、终端、越界明细及摘要只计算一次，
仍分别保存两组事实。复核时重新计算并比对两份摘要，等值的两个对象仍各自检查。角色摘要按固定
字段顺序保留原数值规范化、正负零、原生身份及区间。邻接核验仅在同一次观察内复用已登记边、
角色位置和关系序号的索引，原生权限、覆盖范围及后续归属各自核验。原工作量上界不变。
每个原始／当前越界模型角色单独保存原生 binding 的 identity、代表及完整区间；未绑定时全部原生字段
为空。绑定存在只表示记录了观察，不替代独立角色权限；未绑定模型终端不能冒充已观察边界越源的反证。
原失败不因后续 fit 成功而获得新权限；当前状态重新失败也阻断资格。Source-terminal 分类只证明真实
TIFF 外缘的截断位置合法，不能冒充 canonical holder 准入或改写原坐标。
Cross 使用 `lane_preparation.prepare_template_cross_context` 的同一规范 owner：只共享候选无关 base registration，
重新编译该成员的纵向域、局部 refinement、初始 H、aspect 和直接 H 校准。直接观察到的 adjacency ordinal
由本成员的原生连续性证据推导，不能仅由关系标签声明。无法匹配本 fit 的 lattice 不进入其
placement；资格缺口和真实矛盾分别保存，不借首选的 W/H/Cross。
自身 W/H/Cross 前置证明不通过的成员保留全部已评估事实，标记 `output_prerequisite_unavailable`，
不再物化下游固定输出或预算；这表示未评估，不表示预算通过或成员已被物理排除，全集共同窗口仍失败。

`template_output_qualification.py` 独占不改变解释的独立几何资格核验及其 Cross 上下文数据合同。
历史 wrapper 继续拥有真实 scope／record、重建过程、未决选择和费用；共享核心不要求或制造历史 key，
不运行像素、fit、LP、完整输出投影或内容检查，也不选择 winner。普通提案和历史成员共用逐项预算归属
检查，预算必须按原顺序绑定同一份 output geometry ID，不能借同数量的其它输出预算。
每个 Cross solver 键按角色和完整原峰集合登记，只排序一次原峰和 solver 身份。逐组重建原峰集合并
核对全等，重复出现在不同范围的完整成员仍各自记录。主路径按 solver 列表排序和各组原峰的三遍
线性核验预留资格工作，分别覆盖建集、全等比较和有序证明检查。
历史成员的 `gaps=()` 只有在自身准入证明存在、全部适用 native／Grid 邻接确有匹配证明，且原有
W/H、角色、域、membership、窗口及预算条件均成立时才能表示合格。清空缺口、删除 proof 并清零
对应工作字段不能建立资格；W unavailable 仍按原 Grid 合同处理，不新增统一否决。

每成员在原六百万完整验证池中先预留 `128+32R+8R²` 次新增完整性及身份核验上界，再开始原 admission
和重建；不足时该成员保持未评估，全集仍不得输出成功前缀。费用单列为
`qualification_check_work_bound`，不借旧 Grid solve 或原生方向费用。若重建未能形成 phase，核验在空输出和
预算绑定检查后返回，按准入记录的 R 结算 `128+32R`。只要形成了 phase，即使它还有缺口也计全额。
适用性按已有 role／relation
流式核对，不建立第二份关系索引、序号数组或数值缓存。正资格还重放本人 partial-role 的 aperture-domain
包含检查及 enclosing conflict，不能通过删除失败标签跳过；每角色只有上下边各八个原区间角点计算。
只有确实进入这项正资格重放的 P 个 partial-role 才另收 `512P`，在构造 proof 前从同一剩余池预留；
不足时先记录 `work_bound_exceeded`，不执行重放，也不授予资格。已有缺口或独立 native output 分支
不执行这项额外重放，不再按 R 个假定 partial-role 收费。constructor 从本人事实和实际分支重建应付
费用，正资格不能删除或少报此项费用；其它原有检查和工作继续保留。
Direct-role traces 已由原 typed owner 保证严格有序，区间端点直接使用首尾原值，不再扫描完整 tuple。
核验临时界为 `8192+4096R` bytes，覆盖原与重放的 aperture facts 同存；它对所有合法 R 均不超过
已在成员启动前预留的 `8192+512R(R+10)` 原生关联 scratch。两个阶段不同时执行，共用同一已准入池，
并将实际核验上界计入成员峰值；不新增存储额度。原生关联 fingerprint、Cross H 重放及其它已有本体
检查仍由原 owner 计费。原输入、原数值、全部成员义务及内容／最终 Gate 保持；当前报告 schema 为 195。

普通 primary 的独立几何核验由 `template_current_output.py` 消费本次实际产生的输入，不调用历史成员
重建、不构造历史 key、不重新选择 phase，也不改写完整竞争。Preparation 在 Cross 校准前保留原始
source 对象；`InitialCrossSourceInput` 核对 H 仍是原独立扫描窗口 prior，后续不得由已选 H 反推初值。
`SourceGeometryReconciliation` 替代原匿名 source 合并，保留至多两条真实 lane 父状态及原交集结果；
普通输出只可使用本人 source，或包含本人父状态的该原交集，不能借另一份 W/H。

`CurrentOutputQualification` 绑定实际 primary placement、原顺序 outputs／budgets、原 phase 的小型
几何事实、本人 retained adjacency、实际初始／最终 Cross 上下文及原完整 registration identities。
独立 holder／source-domain admission 与所有适用 native／Grid 关系先付费再核验；缺证保留 typed gap，
不以空缺口或拟合成功建立资格。Cross 的全部原纵向 group 必须逐项等于本人完整 domain group；重复的
相同 group 可表达同一要求，但原 group、覆盖行、authority ID 和竞争集合完整保留。不同 group、未决
Cross 或另有照片 scope 不沿用该证明。已有完整共同 H／逐照片输出继续使用自己的完整成员 authority。

该记录分别保存几何与整份输出状态：本人预算失败仍可保留已成立的几何事实，整份输出不得合格。
普通 provisional winner 的 `selected_output_footprint` 必须具有 supported 几何核验；原内容、完整竞争、
独立预算及最终 Gate 分别判断。几何未通过只使该路径进入 Review，保留原候选及物化结果，不自动选择
另一方案。Partial-role aperture 结果由本次核验交给原 selector 复用，未执行的检查仍由原 owner 执行。
局部补边成功拟合并登记，不表示原查询中有歧义的峰已经完整枚举或独立排除；已拟合观察的完整
membership 与原始局部竞争闭合分别核验，不能用某个当前窗口的安全标签代替后一项证明。
报告从同一小型事实重放结果，开发报告进一步核对完整原 registration、预留费用及仍活父对象。

当前 primary 已完成几何检查、但本次 Cross 的 membership／局部作用域未闭合时，缺口单列为
`cross_membership_incomplete`，不能并入预算通过或原始 Cross 已 resolved 的摘要。该缺口可以请求现有
逐照片完整 Cross 恢复流程；新请求不改变原全图 scope、winner、失败及资格状态。恢复必须消费实际
保留的 `InitialCrossSourceInput`，不以未获资格的全图 Cross 校准 H 作为新的独立输入。仅当该 lane
覆盖完整 source，且原初始输入、实际 primary 与 source 父状态相符时，才可请求此项全源 H 恢复；
不借单 lane 为多 lane source 重定尺寸。其它未评估、准入或几何失败不因此取得恢复权限。
已有早期逐照片登记由原 collector 继续使用，全部 source、membership、pair／fit 和内存余额仍从
原前缀扣减，不重置上限或重复登记。恢复输出继续由完整逐照片成员、原生尺寸、内容、固定窗口及
独立预算证明决定；不能直接转授原 primary 资格。Runtime 与报告回读均绑定同一真实初始 H 输入。

整幅短轴保护是当前 primary 的独立包含证明。源只包含一条覆盖整个 TIFF 的 lane，短轴全部像素单元
须同时落入固定请求高度和物理 H 下界对应的固定高度。现有 phase 已独立选定照片序列，首末照片各
有原生锚点，每处相邻关系均有实测正间距材料。长轴各已绑定角色必须具有独立于 W 的坐标权限，
使用完整原生直线域、方向和已连接 raw 区间在 TIFF 短轴两端求包络。缺失的外侧 START 或 END
以相反原生边及格式完整 W 范围保守传播；每个内部分隔两侧都须有独立边。全源短轴的可见性
已由输入栅格给出，原 Cross 的竞争、状态和拟合记录按实际结果保留。

每格保护矩形由长轴完整包络与 TIFF 短轴像素单元域相乘。按源顺序在实测相邻包络之间选取最早
可容纳此前固定宽度的像素单元分界，整组用同一分界限制相邻窗口。任一格容纳失败或没有完整像素分界
时，独立证明不可用。请求尺寸保留源初始独立 W/H，短轴中心取实际源中心；现有源边截断、内容 veto、
四侧预算和整张 Gate 校验实际裁切。普通及开发报告重放原 phase、实测长轴边、完整来源、窗口和
几何父项。全套检查从当前 primary 的工作量与内存池预留，原 Cross 资源上限继续有效。

单 lane 覆盖整张 TIFF、用户指定一格且原 H 下界含余量可覆盖短轴时，独立实测的一组完整长边可进入相位
竞争。原暗色分隔提供同源片基参考和贯穿短轴的实测材料墙。另一端由全部原测线及全宽 RGB 核验真实扫描外缘。
末端片基分段时，每条原测线分别核验内外接点落在同一块片基上，所有接点须接到同一实际画面及扫描外域。
画面在三个原空间区各有已登记内容，另一条长边须连到该画面及实测分隔。两条长边各自保留实际接点、原核
余量与联合直线域，真实扫描外缘另进入输出保护。

分隔之外的原扫描区先登记全宽同色扫描区间。具备贯穿原测线域的同源不透光材料可闭合其自身区间，
材料两端分别以已登记的有符号原接点连接已实测的扫描区间。其余像素保持可能有画面。只有剩余各段的
最大宽度加上原斜率及测量核保护后仍小于完整 W 下界，独立边对才进入相位。原相位成员记录及显式张数
继续保留，W、Cross、内容、固定窗口和两级 Gate 沿正式链路核验。筹备、实测和保留对象使用同一来源
工作账本。报告重放实际原测线、材料墙、连通掩码及边界，黄金验证另从原 TIFF 检查实测区域和掩码。

当照片顺序已独立确认、全图 Cross 仅缺长轴支撑范围，且原逐照片 Frame 未产生输出时，
`native_scanner_stock_partition.py` 可补测完整短轴保护。它要求原独立 W 已支持、H 下界含余量能覆盖
整条短轴，并先取得真实 TIFF 末端沿全宽的同色扫描背景。另一端用同一原 RGB 逐行核验，端部
颜色开始变化前按原 gap 保留过渡。全部原测线用独立片基色域登记材料段，真实末端段对应原读区，
其余每道内部材料段各读两个宽核以内的核心。核心的同一片基分量须沿原测线连通。在连贯的原行内，
片基各侧须到达真实 TIFF 边缘，或经双尺度有符号过渡连续接到实测扫描背景。各格在实测分隔之间的
三个短轴空间区分别取得原场景读数，未实测的像素留在可能照片范围内。

用实测分隔和两端围出的每个可见照片区间按源方向关联到当前相位的全部序号。固定窗口同时保护原
长轴 mandatory 范围、该格可能的全部可见像素和扫描 TIFF 的完整短轴。片间净距不足时，按第 10 节
核验固定留边。尺寸、原相位与原 Cross 记录继续保留。仅在第 10 节完整短轴内的扫描背景
另有原图证明时，最终窗口可逐格去掉已核实的外部背景。
相位准入、原 native/Grid、内容检查、输出余量以及两级 Gate 均核验实际窗口。报告重放实测 RGB、
片基分隔、原场景、源方向、旧 mandatory 和新窗口，并核对晚期证明使用的源预算。

该测量使用扣除原 Frame 后的源余额。另一端外域面积为 `A` 时，预留 `16A` 次值访问、
`4096+32A` bytes 临时量和 `4096+12A` bytes 保留量。分隔核心面积 `A_i`、片基色面数 `F`，
按 `Σ(192+16F)A_i` 次访问预付，并保留全部原 RGB 和密集掩码的峰值。每格每个空间区沿长轴
至多读取五个原占据格，沿用原场景库存与原色域测量额度。所有已付费的部分测量留账。

同一入口也可复用已完成的原片基分区。每道分隔在同一侧直达 TIFF 边缘、另一侧通过双尺度有符号
接点抵达同色背景时，可以复核两端。若至少两道分隔独立测得双侧完整同色背景，也可复核其余分隔的
窄背景和截断接面。两端使用原终端计划，各自沿整个短轴逐行比对这个独立色值。
两端都须测到颜色变化，且变化前的全宽连续同色段须超过两个过渡核。各退回一个过渡核后，按原分区
的八连通可达范围保护全部可能画面，保留原 mandatory 和整张 TIFF 的短轴。截断接面须在两格实测
范围之间，按完整像素单元同时纳入相邻两格的强制保护。缺少任一分隔、独立背景或两端任一处无法
确认时，不提供整幅裁切依据。原保护多边形共 V 个顶点、N 格时，仅测原顶点极值、分区和固定矩形，
逐顶点一次读取对应轴坐标，同时求两端极值并登记顶点数。含复核预留
`4096+4096N+32V` 次工作、`8192+4096N+256V` 字节，原生线域无需再次投影。
报告按原 placement 复算顶点及实际保护范围。
已有完整分区时，优先复用全套实测分隔。另行测到的每个全宽端面必须与分区同源、同通道、同查询、
同轴且尺寸一致。逐端核对原色值、未退回过渡核的变化位置和两次读取重叠区的全部 RGB。任一不符，
保留读数并停止该项资格证明。仅在缺少完整分区时，才可从唯一已确认端面重新登记各道分隔。
末端两读区总面积为 A、照片数为 N、各端重复读取的像素数之和为 D 时，预付
`8192 + 16A + 512N + 24D` 次访问，保留
`8192 + 12A + 256N` 字节，峰值另计 `20A` 字节。报告保留两端原 RGB，重放同一查询、全部接点、
原分区、两端保护范围、实际窗口和源费用。报告 schema 为 291。

照片顺序已独立选定时，`native_optical_compartments.py` 可在原 Frame 恢复后核验同一 TIFF 中各照片的可见范围。
已解析 Cross 沿用完整 membership 的片基供样，处理局部补边歧义。单 lane 覆盖整个 TIFF，独立 W/H 原值
保持且 Cross 还存在不同 aperture 配对时，可实测全部照片的可见范围以核验固定裁切，原短轴解释与搜索状态继续保留。
后一路径由 `native_optical_stock_origin.py` 复核同一暗带唯一合格的三地区原结束边。该边须接到独立的双尺度
原图轮廓。在完整原生投影外侧的保护距离之外，用每条原测线及左右一个 gap 偏移共三条局部原线供样。
原供样区间须位于已核验材料段内，并与该段通过的原图读区相交。

长轴使用全部原始测线的 RGB 中位数登记可能的片基段，短段下限为两个原 gap 核。每段核验实际原图的
片基连通、双侧有符号光学接点以及从片基到扫描背景的原像素连接。居中读区未闭合时，仅在同一登记段
内按顺序复核去重后的两端等宽读区，记录全部已读范围与结果。两个光学外缘均须经过全部已核验材料段。
TIFF 两端逐原列检查完整 RGB 范围，保留归属仍有疑问的边缘列。

若仅多一道紧邻实测 TIFF 端部的材料面，`native_optical_terminal_collar.py` 可复核端部。实际扫描外缘与该面
的距离最多为两个原宽材料核。近零 RGB 区须为单一不透光连通体，原登记的全部同向测线须接到贯通的有符号
轮廓。不透光体独立实测的两个光学接点须与全部材料面同属一对扫描外缘。外端仍有占据见证时，逐原行核验
见证与不透光区及其有符号轮廓的交叠。由实际 TIFF 端部到该材料面的整个范围继续进入最外一张照片的保护，
并核对它与已独立确认的各照片长轴定位及格式宽度下界的关系。完整材料面仍进入外缘及报告复验。
内部分隔须建立与配置张数一致的独立连通区域，每区均须有三个区域的已登记原画面内容。

每张照片用连通区域的完整长轴范围和外缘的逐列短轴保护复核固定窗口。原 primary 的完整保护区域
继续进入同一窗口。照片顺序、独立宽高、原始来源、内容检查及裁切余量沿用正式准入。原始 Cross 与局部补边账本
保留仍存歧义。RGB 中位数组、片基读数、双侧接点、终端逐列 RGB 范围、不透光端部原 RGB 和扫描外缘掩码
从同一晚阶段原图额度预留。普通及开发报告复验各项测量、完整分区和实际裁切窗口。开发报告重建原 primary
保护。报告 schema 为 260。

已独立选定长轴解释、共同 W 受支持、且剩余邻接缺口均为两条推导边的间距跨零时，可在最终邻接核验中
测量一次原图片基。原间距代表值须非负。全部合格供样计划先预付，再逐一核验原始双尺度有符号终点。
只有唯一通过且供样色域完整时继续。每条实测片基墙须接到同一对扫描外缘，形成与配置张数一致的
连通分区。每个邻接的两条相反外边须有独立直接权限，原测线上每个接点的整个位置区间均须落在
本人分区。保留原跨零区间、两边身份和对应实测墙，仅排除负间距。该测量不改变相位排名及 W、H。

额外一道有色端墙须紧邻真实扫描末端。原始直接边覆盖全部测线，逐线在原误差内接到同一片基连通体，
相邻测线之间的每列均有连续有符号轮廓，墙外没有已登记场景。端墙保留在原扫描外缘证明及端格保护内。
仅部分高度可见的分隔边，须在同一原暗带上找到实测伴边和中间的贯通墙。自本格靠墙一端起取实测
分区的三分之一，要求唯一连通画面在三个原空间区都包含完整占据格。按原位置和最大斜率误差核验每个
原接点的上下两侧均接到该画面内部。原始角色、测线、接点、片基与原图读区均进入回放。

逐列背景前缀短于本格最浅连通接点减一个宽核时，按侧和原列去重补读。原列的双尺度有符号切点须
与同一外缘分量在同一格同一深度相交，并核验全部外向像素。可确认深度不超过原格最浅接点或最浅
相交深度减原 gap，取较小者。最终外缘仍保留原 gap。未连到扫描轨的端部只保留原逐列依据。

当单 lane 覆盖整源、原短轴竞争仅有不同直接 aperture 配对、完整成员投影和局部精修均闭合、
两轴初始尺寸保持时，逐格保护上述完整实测分区和原 mandatory 的并集。保留原 Cross 歧义和已有
完整共同 H 的优先级。所有固定窗口独立通过资格及余量核验后，无需再启动逐格恢复。缺证时保留
原恢复流程。内容、逐边余量与两级 Gate 继续检查实际窗口。

原图工作由 `optical_topology_work` 在 W 之后、Cross 角色检查之前按源余额预付，失败也记录已用额度。
除原片基及外缘额度外，端部读区面积 A、片基判定面积 B、色面数 F 预留
`8192 + 512A + (64 + 16F)B` 次访问。局部画面面积 C、测线数 R、宽核 K 预留
`8192 + 192C + R(256 + 96K(K+1))` 次。外缘连通掩码 M、长轴长度 L、窗口列数 N 预留
`8192 + 64M + 128(L+N)` 次，实际补读像素 D 另预留 `8192 + (256 + 16K)D` 次。
原 RGB 按每像素 12 字节十六进制保留，计入后续阶段存活量。普通报告重放完整原测量和裁切，
开发报告复核阶段余额及原始关联，黄金验证另从原 TIFF 重测。报告 schema 为 288。

`native_optical_aperture_ordinals.py` 可闭合片基接到异色端材的片带。两端各以原暗带、原测线极性和
双尺度过渡核验同一片基接到扫描外缘。端材与内部分隔的原 RGB 色面分别测量。程序只在端材呈现独立的
较暗通道时补测，要求原测线上的普通片基连续接到同一条横贯画幅的材料分隔。`native_terminal_material_interface.py`
分别核验照片接片基、片基接端材的过渡。照片边的物理线域来自实际原测线，原端材接面记录为外端角色反证。
真实外缘和全部归属不明的端部像素继续进入保护。两个独立扫描外缘及各道分隔共同确认完整照片序号，
普通片基的原 RGB 读数用于核验各分隔面与该序号的绑定。

单 lane 的独立高度下界连同固定余量容纳 TIFF 的全部短轴，且照片顺序及原 Cross 成员已独立闭合时，
可用实测分隔、已登记的原画面和完整端部范围核验全短轴的固定窗口。每张照片继续保留原保护，
按第 10 节核验留边，并通过原有内容、边界和整源 Gate。普通及开发报告重放端材与片基读数、原测线接点、双侧外缘、
完整分区、片基分隔登记和源费用。读取、相位投影、内容与 TIFF 入口沿用同一生产链。报告 schema 为 261。

若照片与端材之间存在独立的片基带，允许对该端的额外留白作单侧限制。原测线逐条确认两道接面，
每条连续片基段均须覆盖整道带。原材料掩码在短轴两端之间须有唯一四连通分量，分别以纵向局部核及
过渡核方窗腐蚀后仍须贯通。以最大半测线间距和两头未测距离的最大值、最大可测斜率及过渡核检查
两道接面的最坏位置。保留整带、一个宽核和一个过渡核，界限还须严格位于端材之前及原保护内。
此界限 `interface_stock_limit_px` 与扫描背景界限互斥。保留原生外包、原序号分区和画面见证范围，
只有同源同 lane 同查询的解释选中实测照片边，且短轴方向和纵向投影均独立获权时，才可在出片时
使用该界限。每份解释仍须容纳全部画面见证、原有照片保护和角点。双端独立实测且各成员均确认
该接面时，可按共同画幅和两端测量减少偏宽侧的多余空间，无须存在推算周期，也不向对侧补宽。
材料带像素数 B、测线数 T 另预留 `8192+384B+512T` 次访问、`16384+96B+1024T` 字节，留存
512 字节。序号保护增加每格 256 字节临时量和整组 256 字节留存。复用原掩码，不增加原图读取。
证据或剩余额度不足时保留原外包。普通报告重放原读数，黄金另从原 TIFF 核对。

`template_member_refutation.py` 只归约本成员已经重放的明确原生反证：唯一登记伙伴的关联冲突，或获权
native／Grid 必要联合系统不可行、完整 gap 包络全负。原生身份、当前 fit 和原 producer 几何摘要必须
同时绑定；反证保留实际伙伴或联合 gap fact，不只保存失败标签。缺证、跨零、未运行求解、残差、holder、
预算或一般拟合失败均不能产生排除。成员的原记录、全部缺口和已评估事实仍在账本，
`disposition=physically_refuted` 只解除这份条件解释的共同窗口义务，不排除其原始 observation 的其它映射。
其余记录分别为 `qualified_output` 或 `unresolved`；未知成员仍阻断完整证明。

正式完整输入的正常／实测邻接 phase flow 在唯一登记伙伴反证使候选终止前，可由
`template_projection_snapshots.py` 保留当时已经计算的 input fit、checked fit 和原 eligible projection。
`PhaseProjectionSnapshot.scope=numeric_snapshot_only` 仅证明数值来源，绑定原 scope、record ordinal、
完整输入及原失败 projection 的角色退出 provenance；不保留物理结论、不改原失败记录、scope identity、
候选次序或原有输出资格。原始 fit 与 checked fit 的联合包络不得混用。
历史核验只在该成员自己的 checked fit 和原 scope 的具名 query／pair 上重新调用原邻接 owner；
完整走廊、唯一伙伴、原生角色与完整 signed-gap 条件仍须实际通过。失败标签和 reason 文本不能成为
反证。即使恢复反证，`projection_failed` 及其它准入缺口继续保留，不能取得 W／H／Cross 或输出权限。

`projection_snapshot_context.py` 在读取数值正文前，用原登记观察／band 数、role 数、trace 数和六次
fit 上限，推导原 seed、scope、数值缓存及 coverage 临存包络；先从原 source 池扣除早期测量和该包络，
再准入额外快照。计划工作为 `4096+128*(N+R+Q+ΣT)`，单份完整冻结结构有 n 个值节点时，额外逻辑
存储为 `4096+64n`、来源值费用为 `4096+17n`，分别覆盖正文／引用元数据、一次 shape 预检和至多十六次
构造或父来源核对。不是进程 RSS，也不新增资源池。容量沿用原观察／role 推导的 seed 上界乘六次 fit；
逐份预检剩余来源值和完整正文存储，失败清空整个额外组合，保留已付工作、尝试数与较高峰值。
`TemplateMeasurementWorkReceipt.projection_snapshot_work` 在 source W、coherent、Frame、后续关联及
当前输出之前计入原 `128N_source` 与 `10N_source+32 MiB` 余额；快照正文由 Prepared lane 单独持有，
不重复计入原 scope 存储。完整历史验证另预留其持续存活量，不用历史峰代替存活量。
普通／开发报告保存同一组合和来源费用；严格回放重建实际完整输入 flow 及原余额，额外早期 scope
仍按其自身上下文重放。物理反证不触发额外 fit、LP 或像素查询，仍消费原全集历史验证额度。
历史反证只解除对应成员的共同窗口义务。自动 TIFF 使用选中输出自己的完整资格、内容核验和两级 Gate。

全局 Cross 未闭合且其余成员前提完整时，`template_phase_native_output.py` 可消费本 source 已冻结的逐照片
测量父项。成员先由自己的原生边、direct-role facts 和 W 建立全部原生 domain；自身 W 与当前测量父项的
W 必须各自 supported，完整物理输入逐字段相同。两份真实 W 的 `authority_id` 和 `placement_scope`
分别保留；只有这两个来源字段不参与物理输入相等比较。原生绑定、完整 joint、ordinal、anchor、方向、
source extent、完整原 query 与全源投影边界均保持，不能凭位置相近、相同 ID 或成功前缀消费测量。
原测量 scope 不改名；成员自己的 domain 证明其完整计算范围与原 scope 完全相同。Source geometry
仅允许独立保留派生 `geometry_id`，其余物理状态、格式、原始 observation IDs 与 scale authority 必须精确相同。

`template_cross_numeric_reuse.py` 只复用该父项已经完成的完整逐照片数值问题。每张照片从自己的全局
context 编译 Cross input，逐字段核对原 native／coarse binding、全部原峰／区间、方向、H、权限状态、
全部结构上限与剩余 pair／fit 额度。唯一可不同的派生字段是 `aperture_aspect_ratio_authority.authority_id`；
成员仍由自己的 W 重新生成该 authority，再由唯一的 `resolved_cross_aperture_authority` 重建 direct-H／
ratio consumed／blocking 权限，不复制旧权限标记或改写任何真实 ID。原全部 group、conditional 与 enclosing
成员保持。输入不同或完整成员不成立时保留原缺口，不启动新的原峰跟踪或 Cross 拟合。

未 resolved 的逐照片结果只允许完整的 `NON_EQUIVALENT_FITS` 多解集。此时保留调用者原有的
aspect authority，禁止用展示解取得唯一解的 H 权限。仅在 Gate 后已有原生 `retained_best_review`
完整输出且没有材料、纹理、外部、片基前沿或接触追加处理时，才可为该历史成员重建全部叶。
成员用自己的 direct-role 和通过原拟合复核的格网，逐叶重新投影。`template_retained_frame_geometry.py`
逐格核对全部约束、原测量、通道、尺寸和保护输入。仅允许新 placement 编号、各自已核对的 W 编号和
直接最小二乘与有界直接最小二乘之间的求解来源不同。全部输入一致才可复用原叶的几何计算，重绑到
新投影；共同窗口、资格和预算全部重算。回放按原观测、跨度和高度恢复包围边的中心证据编号，
保留原几何编号，新共同窗口只允许一一对应改名。报告 schema 368 记录 `rebound_output_count`。
全源预留不变，成员累计计入比较、投影、重绑和全部预算，仅扣除尺寸测量不会对未决或多解照片
启动的供样投影。没有合格父项、约束不符或超限时保留缺口。

该分支始终为 `conditional_member`，phase 保持 unresolved。`ConditionalNativeFrameContext` 将历史 key、
自己的 W／domain 与原测量 scope 分别保存；输出逐 leaf 重新 compose／project，并重算本成员所有 slot 的
共同窗口和每 leaf 预算。Long-axis outer assessment 也从自己的 fit／source／全局 Cross 原始数值重建。
`PhaseMemberNativeOutputProof` 保存完整 slot→leaf 映射、独立 metrology、权限、原测量引用、已启动工作和
失败结果，不在每个历史成员中重复保存完整 tracking／family 原始线账本。旧 single-placement 与新原生
输出形态互斥。任一前提或预算失败仍是 unresolved；完整逐照片条件资格不选择当前解释，也不授予自动输出。

完整历史成员的共同尺寸／窗口仍须单独覆盖每份解释在每个 slot 的所有 native leaves。现有 single-placement
共同窗口不能接收或嵌套逐照片 Common，不能重复历史 key 平铺 leaf；该完整证明尚不具备时明确 unavailable，
保留所有已独立合格成员和其它未闭合解释，不借某个成员的窗口或 source-size 结论替代历史全集。

成员证明核验条件几何与保护预算，内容核验和两级 Gate 在实际共同窗口形成后执行。
`template_common_source_size.py` 从每个解释均独立认可的完整原生 pair 重建共同 W，至少两对原始 observation 与
evidence group 均不重复。经原图分隔与终端独立确认的完整照片 pair 也可提供共同 W，仍保留每个成员的 W 资格。
共同 H 从每个成员都已完整关联的同一直接 aperture top/bottom pair 独立重建，
不消费 W 推导的 aspect H。各成员原有完整 Frame、direct-lattice、W/H 和输出保护保持原样；共同测量的固定
代表必须落入每个成员自己的条件尺寸范围，否则明确不可用，不能再从区间交集中另选数值。
完整 producer 账本按同一纯 owner 分成具名反证集合和仍需覆盖的完整集合；各 scope 与历史全集均保存精确
分区，不能以缺证或更有利的子集替代后者。仍需覆盖的全部成员都具备条件资格，并有相同固定 source W/H
身份或上述独立共同尺寸证明后，才使用共享固定框 owner
核验逐 slot 共同窗口及每个成员预算。各非空 producer scope 的尺寸与窗口另行具名保存，严格核对本 scope
的完整分区和全部 slot；scope 通过不替代历史全集证明。全部成员被反证时保存 `empty_member_set`，
空集合不产生尺寸或窗口成功；只剩一个成员仍不进入本分支的 plural 共同窗口，也不晋升 canonical winner。
`common_outputs` 可保留预算失败窗口作为诊断。`state=supported` 且 `common_failure=null` 表示完整窗口验证通过。

`native_aperture_compartments.py` 从原生 16 位 RGB 核验片带终端、片间材料及材料到真实两侧外缘的连接。
真实终端须与 TIFF 外缘连通并与原逐测线峰对应。每道分隔须由原测线约束完整材料载体，并检验两侧各自的
原生接点；未测像素按可通过处理。各连通区域须包含三处独立横向区域的原照片纹理证据，按实际空间顺序
登记。符合分区的原始照片边可传播同号关联，明确落入另一分区或被已测末端纹理跨越的旧角色可获得具名反证。
固定成员重拟合只在同一道已证实分隔的原生角色上扩展关联，保留原测线、坐标、拟合用途和已有来源关联。
片夹准入失败且末端 Grid 角色未绑定时，已确认的真实终端外侧可为同一联合求解提供单侧界限，继续核验原 holder 准入。
对推导保护量使用分区边界前，保留可见的实际拟合几何和所有独立已获权原始边的完整区间。

两端照片直接接触 TIFF 的均匀外部时，`native_aperture_raster.py` 可从原登记峰和三处横向区域的
原生照片纹理确认终端。分隔读区取自原生边对及其已登记的聚合来源，缺一面的读区以另一条完整测线边
和格式允许的材料宽度限定。每道分隔都须量到同一片基材料到两侧真实外缘的连接，外缘颜色与同侧原生
终端登记相容。未测区域保持开放。
规划读区时，按同一条边的两个方向端点各算一次正切，逐列批量复算四种边际组合和全部联合顶点。
两个参考线分别保留，沿用双精度先乘后加减的次序，最后逐列按原开闭边界取整。临时数组在原每列
256 字节预留内，按原列数和顶点数计费。单边保护读区用整个短轴的联合投影一次包住两端，
仍按每条原测线的峰范围和极性保留各自的方向窗口。场景格和片基条纹共用连续通道的中央顺序统计，
偶数个像素时保留两个中央值之和，按原双精度半码核验颜色和记录原值。
局部原生接头只确立分隔与照片顺序。独立原始边对仍须通过短轴、位置和保护核验。

`native_frame_rails.py` 在原分隔带的同一测量余额内使用两侧已登记的原生边规划独立原图读区。两种尺度的
三通道有符号响应须在同一连通域完整命中该侧原始峰。缺少可行直线方向的原边须在全部已登记测线上获得
连续响应。测得的位置和方向外包只扩大逐格登记要保护的原边不确定范围，原始边、相位、坐标和尺寸资格保持。
已有两处原高度区确认片间材料时，可以核验双侧局部接面。原逐格登记先补足方向外包。由独立 rank 3 坐标
系统补测的照片若仍缺局部长边归属，`native_frame_contact_stage.py` 在整批短轴登记后只为已绑定的原边对
追加读取。暗片基颜色由同一分隔的两侧原边和共同原测线测量。
先读共同原测线中允许片基内部最窄的采样格。任一原测线无法同时命中原生双侧有符号响应，或实测允许的
最宽内部无法容纳原对比核时，保留已读采样格和失败账本，按该部分实际范围计费。通过的原采样格复用中位数，
全读区仍须独立完成连接和片基核验。追加接面消耗同一源池的后续余量，报告按原绑定、完整拟合和测量预算重放。
参与证明的连续读区应在每个原测量格与两侧画面有明确的原 RGB 差别，并与原片基连通。只有对应原生边及相邻边
均与本成员保持一致、同格另一条短边独立测量成立，并且局部长边的全部原始测线都在测得范围之内时，才支持其
同照片准入。该证明负责局部长边归属，尺寸和输出保护由原共用窗口合同核验。报告保存原读区的 RGB 中位数及
完整工作账本，由普通和开发验证重放。
需要补足原聚合边归属时，在同一已测分隔的局部测线复用材料连通域，以双尺度原 RGB 和原 broad 峰
重新核验两面。获证的关系保留原 band 身份及完整间距，同组观察合并计量。
未产生替代拟合的失败投影保留原事实及失败原因。物理反证比较实际存在的原始与后续几何。

双直接终端因登记峰无法计划原图读区时，正向片带可核验一端带长引片、另一端直接露出的原图分区。
`native_aperture_leader_connection.py` 使用既有原生测线限定两处引片界面。引片片基须与独立内部分隔材料相符，
双尺度原 RGB 响应、片基连通和原照片场景须分别闭合，引片读区内的占据观察也须与片基颜色相符。
另一端由原始峰的半像素界面和三处连接到画面的源单元确认，内部分隔仍逐道与各自两侧的外缘相接。
完整分区至少有两道不同分隔时，可核验首张及末张各自面向外侧的分隔边。每道分隔的原始 band 别名须唯一
登记到同一直接边，独立的聚合原峰与直接边须在同一已测材料上通过双尺度核验。首尾实测终端和不同材料组
形成两组独立原生 W。尺寸采用原生边完整位置区间和格式物理范围，每个保留成员仍独立接受共同 W/H 和窗口检查。

原体系无法计划实际读数时，`native_raster_guarded_partition.py` 可用原登记的三区域分隔读区、同源窄
带和已登记别名，核验由弯曲片基构成的完整分隔。各原测线上的材料须处于同一连通域，其两端各接到真实
TIFF 外缘。颜色前置过滤只排除必然超出原片基色域的像素，剩余像素沿用完整色域判定。
两端原图界面在原测线上须精确命中。漏登记的接点只用同查询、同尺度和同极性的唯一原峰补齐，完整保留
原峰、补充点及同一实际外缘的其它身份。向内连通区按原图独立核验三处横向场景。
已付费的端部读数未形成唯一片基参照时，仍可在剩余额度内核对原登记分隔。先保留全部有序读区，
每个触及 TIFF 端部的方向至多多出一道。只允许移除同端最外侧、已登记同向面与实测外缘相关且读区命中
该外缘的分隔。两端不得共用一道分隔。余下完整分隔均须位于实测外缘之间，数量与照片数相符。
外部颜色采用外侧整行
及两侧原像素的各通道实测范围，
至少两个通道在一个原量化色阶内。记录 TIFF 外围连通分量在各原测线的实际接点。对原峰未精确命中的
外缘，保存原 RGB 测线。在各测线上从外部连续回溯，以同一实际接点的双尺度有符号响应和原峰完整区间
核验是否属于片带外缘。
缺少内部分隔的一面时，允许以另一面的完整原测线区间、全方向投影和受物理间距约束的局部读数计划
补测同一片基连通域。内部分隔必须逐道跨过所有原测线并接到真实两侧外缘。补测的独立片基颜色只取自
仍属于已登记内部分隔的完整原边对。仍有其它竞争读区或存在无法量到的接头时保留未决。
完全落入单一分区的原场景格可核验历史解释的照片序号。触及片基或小孔的格继续待核，触及多个照片区则整批
沿用原判断。片带外缘保留为独立事实，照片边、宽高、短轴竞争及裁切继续核验各自原证据。
采用外缘复核得到的分区仅凭原边与照片区间的物理分离排除历史角色。末端片基颗粒与局部外缘接点仍需
独立的画面证据才能在同一分区内反证照片边。
每侧按同一分隔读区内唯一登记的直接边与 broad 别名复测。外缘复核确认的分隔也可使用唯一登记的
cross-height 别名实测分隔的一侧。原分隔的直接边和唯一登记的 cross-height 别名已获相同角色且别名有独立新测线时，
也可在同一道贯通片基上复测。两条原峰族保留各自坐标和极性，双尺度原 RGB
须与同一已测片基连通并通过所有原测线。分隔内侧和外侧可独立成立。已确认的原角色只能恢复同一历史
成员被投影移除的原绑定，保持局部用途和完整区间，继续执行该成员各项资格核验。外缘复核后独立确认的
片基接面只在同一照片数、方向和实际序号进入直接角色资格，可作为已核验邻接的一侧。相邻角色仍依照原
部分高度边对检查。原角色仍有分区歧义时不得恢复。规划、掩码解码、局部连通和双尺度取样在同一原图余额内逐阶段预付。
分隔只登记一侧时，若另一张照片使用了同一原边，先核对直接边及独立别名在整组原测线上实测的
片基方向和归属。各历史变体必须保留相同直接边、完整位置区间、联合直线域和零位移。原边缺测、带有
连接修正或分隔另一侧也有登记时，沿用既有检查。对每条测线的完整像素单元保留原边全部位置和实测方向
的组合、原生联合直线域、保护区间、原峰、双尺度接点及其联合域。只有相邻两条原测线都在同侧严格离开
按局部半窗扩张的目标照片分区，才排除把该原边用作分隔另一面这一解释。未测方向仍用原方向上限保护。
这项检查只在原分区及场景反证尚未成立时执行。按分区、计划、变体、测线和直线域顶点数在成员余额内
预付，余额不足保留竞争。报告 schema 292 的 `opposite_face_id` 记录该接面的独立别名，回读时按原峰、
两侧登记、原解释和实测分区复算。其余成员、独立尺寸、短轴和实际窗口继续核验。
受守护分隔内的 broad 别名对应多条原直接边时，全部别名必须属于同一原峰证据组、同一接面极性和角色。
其中一条的原峰集合须严格包含其余原峰，且完整位置域覆盖其余区间。保留所有原边身份，以包含边和 broad
别名在原分隔上通过逐条双尺度及连通核验。两张照片的四道分隔分别具备完整原测线接面，且没有跨分隔原峰
重用时，使用两格实测原位置范围核验共有 W。宽度沿用各原生边的完整区间，保留同一面的有效原登记，按全部
边对取保守宽度包络。实际照片的 H、成员 Cross 和窗口保护继续独立核验。普通和开发报告重放别名、完整接面、
宽度边对及预付访问和存储。报告 schema 为 277。
原图分区已证实后，每格按原测线选择两端已归属的画面单元，复读该单元在实际原测线上的 RGB。
整段原像素及双尺度中位数须离开三份同源片基色域；原像素还须低于各侧已证扫描背景的保守色域下界。
触及片基或扫描背景的原像素继续待核。各历史变体都保留
同一条缺完整方向的原边时，用原峰完整区间和各变体的保护包络复算。三个独立区域的同原测线须共同
证明画面越过该边，或该边完全位于具名照片分区之外的同一侧，才记录物理反证。测量始终使用原测线本身。
原源域双端直接登记时，原分隔接面须覆盖完整原测线，才能送入同一照片序号的历史角色资格检查。
`native_material_face_connection.py` 在每条原测线的有限读区批量计算各尺度的滑动中位数。
同一窗口被相邻候选接点引用时复用原数值，逐接点保持有符号光谱比较和片基连通核验。工作预检分别计算
原 RGB 行、滑动窗口和每个接点的比较费用，单次负面读数及光学补测继续计入原源图额度。
原登记双边覆盖完整测线时，窗口中位数未能确认的接点可在原缺口上限内复核原列及相邻一像素列。
接点须落在原峰区间，源列上的完整像素单元须与原联合直线域相交。片基侧须连接到已在原图闭合的
分隔分量，双尺度原 RGB 中位数须分别通过同源片基与外侧画面的色域检查。原峰的完整区间仍参与
联合几何核验。schema 255 的报告记录实测列、接点及原 RGB，普通和开发回读逐项核对分隔掩码、原峰、
色谱和整批预付的访问与存储。

`native_separator_face_extension.py` 与 `native_stock_partition.py` 共同核验有宽材料分隔的片带。分隔补测前先
检查片带两端实际外缘色域，预检的原 RGB 极值同时用于后续终端读取。完整原分隔提供同源片基取样，
供样前按原测线覆盖、精确读取费用和当时余额核验。更高对比度的供样超界时，可使用同一原片带中其余
合格分隔。未准入的可选供样不消耗下一阶段的测量余额。补测的完整接面读区同样逐组检查峰值和总费用。
原双侧区间限定接面读区。每面在原测线和缺失区域的原宽缓峰上独立核验双尺度有符号
RGB 过渡，再与完整原方向和位置区间求共同物理域。只有同一道实测片基同时落入各原走廊、两侧各自接到真实
TIFF 外缘时，才可为原边恢复同一区域的支撑。完整片带分区须有两个独立实测终端、每对相邻照片各一道连接
真实外缘的分隔，以及各照片三区域的原场景。同一片基且未连通的读区、原场景交叠与工作不足均保留为待核。
当已闭合相位中的相对原角色各自落入实测相邻分区时，仅以中间实测片基确定两张照片的拓扑顺序。原始带符号
区间、原宽高、坐标和保护范围仍完整参加输出。普通和开发报告绑定原来源、测量计划、原生角色及同一源工作
池，复算接面、各次片基读数、连接和完整分区。

当完整片带分区仍未闭合，`native_terminal_stock_faces.py` 可核验原末端片基的内外两面。外侧沿原测线
读取到真实 TIFF 边界，层内连接同一片基，内侧连接三个独立空间区的原场景。片基颜色只取自同一来源已登记
的内部分隔。已证外面排除该面作为首张 START 或末张 END 的解释。原生外包
`required_source_normal_px` 原样保留，用于原始角色和接面关系检查。

仅当同一末端另有完整原图逐列读数，才可约束外面在扫描背景内的外推。全宽各列从实际源端到
第一次颜色变化须为同一近白 RGB（每通道至少 `65535−NATIVE_CODE`），连续深度至少一个宽核。
最早变化的像素单元界须落在原投影内，每条外面原测线也须覆盖自身的实测变化。以全宽界限和
全部原峰区间向外最远处再保留一个过渡核，只有严格缩小外推时才记录 `full_width_stock_limit_px`。
仅当短轴具有完整物理方向和已通过的纵向投影权限时，才在原片基外包上应用此单侧界限。
整轴分区用原外包定位相邻格，整轴替代也不授予统计拟合新的投影权限。内侧、照片线域、原峰、
局部残差和四角仍完整参与计算。截断、恢复接面、仅有离散测线或其他分区提供的端点时保留原外包。
对双端实测的周期格，全部成员一致、完整保护至少覆盖物理宽度且两端都确认外侧偏宽时，
不再向内侧分配可选留白。复用原读区、原峰包络和测量预算，不增加像素访问。每端额外保留一个标量，
逐成员检查至多两端。报告从原始端面读数重建，黄金另按原 TIFF 复核包括测线间的全部像素。

**只在成片时核对片头片尾的扫描背景**。上述全宽读数已经找出整端每一列从源边开始的同色背景。
若所有内面原峰的完整区间距最早变色处均严格超过过渡核 g，并且变色处向源边退 g 仍在原
全宽保护内，记录 `scanner_guard_px`。此值只标明可能多留的扫描背景。原外峰、片基外包、
边界残差、角色判断、相位竞争与各成员原始窗口资格完全保留。离散读数、局部接续、截断、
端面恢复或短轴缺完整物理方向时不能用这条规则收窄。

仅在整源原方案已有资格、两端相位锚点独立、各成员均绑定同一内边且均有该端完整证据时，
沿用 `measured_transport` 的两端投影及中心判断。原保护须在源长轴内，原名义四角、可行域和
两端倾斜投影都须在变色处内侧并留足 g。两端预测一致确认扫描背景一侧偏宽时，只在原过片
核验所得窗口内，从该侧扣减整像素。不得越过最早变色处外侧 g、最近平衡位置或物理宽度 W。
保留对侧、短轴及每个成员的完整横向范围。长轴裁掉的部分只能是与 TIFF 源边连续同色的背景。
原共同保护写入 `field_source_footprint`，由此重算原始分配和全套成员的可见保护、余量，再执行
原内容核验及整源 Gate。普通报告重建全宽证据和窗口，黄金复读原 RGB。复用全部原始测量，
每端只增查一次内面原测线和各成员多边形，时间 O(测线数＋顶点数)，临时空间 O(成员数)。

没有三区暗色终端登记和配对外域引用时，可以复核唯一一条原生暗色窄带。供样边与原峰须独立，两面
为相反符号的直接观测，完整带宽大于两个过渡核且小于局部核。外面覆盖全部原测线，各线末端至少
一个宽核具有同一精确 RGB。后缀对比的内侧取带内一个过渡核，保留完整后缀和原双尺度均值。
内面须有连续三区原测线。每面的原接点各自贯通同一有向轮廓，所有成对测线在同一片基分量上接到
同一个三区画面。只测得外面的测线也须有唯一片基接点并连接同一真实外域，不能提供内面坐标。
供样仅用原测线本人。两面全部原峰范围向两端各扩两个局部核并向外取整，仅在此区域保存和计算条带
中位数。以该区域面积 M 和全读区面积 A 预留 `128M+16A` 次访问，保留完整片基、外域和画面核验。
黄金从原 TIFF 重放原接点、供样、颜色、轮廓和中位数。
两端各有唯一原始边与真实 TIFF 外部连通时，分别保留实测端面。每端独立核对本侧角色、逐测线的
外缘接点、连续外部颜色及片基内外两面。同源片基样本排除两份已量到的端部材料，即使其中一端缺少
照片角色资格。完整片带分区仍按自己的证据闭合，单侧端面核验只影响该端的已绑定角色和原生保护。
内部 aggregate 两面已各自唯一解析到不同原直接边时，其完整三区原读区可作为独立片基样本。带宽须在
原材料上界内。供样按解析后的直接边核验与两个终端的独立性，沿用原读区、同源色域和工作限额。
原图预检按可计划的两侧分别预留保留量，报告复验两份原始读区、测线、颜色、材料来源和已经支付的工作。
一端已独立完成内外接面核验，另一端有完整原测线接到真实 TIFF 外缘时，程序也可用同一份已测片基颜色核验
另一端缺少旧角色的原始接面。补测在原余额内先检查完整读区的最坏费用，逐一重验该端自己的双尺度过渡、
真实外部、片基连通和原场景。外侧原峰在读数计划内仍只是片材观察。成功的保护保留完整原区间并绑定实际内边。
末端内侧由三区聚合登记，且唯一的原直接暗片基对具有全套测线时，可以复核其中一条符号不同的测线。
登记保留原过渡，仅搜索同一已完成查询、同一测线和原聚合范围内与之分离的唯一正确符号过渡。
使用原片基样本和实际扫描末端重放两面。同一材料分量须接到三区原场景，联立实测内面须完整落在保留的
原聚合线域内，与原错误线域无交。补入的原测线须在新线域中重新通过三通道双尺度有符号读数。
该物证只能核对同一末端、同一原绑定的坐标反证。历史变体均保存，只有各变体仍使用同一个不相容绑定时才
可排除该解释。外缘全宽保护、长轴其余分隔、W、H、Cross、共同窗口和 Gate 继续分别检查。
直接暗片基对和补入测线的检索由 `native_terminal_face_registration.py` 负责，在原材料预算内预留索引和
完整线域计算。普通报告重放原登记、材料连通和保存的原读数，黄金分析从原 TIFF 校验片基样本、掩码和接点。
终端读区先核算连通和必要色面筛选。若原预算够做全量色面判断，筛选及浮点复查不能挤占这条路径。
原预算不足以全量判断时，允许按阶段预付。对每个通过必要色面筛选的像素计算全部 F 个色面，
按实际像素数 N 预留 `16×F×N` 次访问，保留 32 列整块的峰值内存。浮点边界仍在复算前按该块全高和
实际列宽预付原整块运算。任何一步余额不足均停止本次证明，已付费用不退，不采用部分掩码。普通报告
复算逐像素筛选费用、复查块和两面连接。黄金对终端读区从原 TIFF 核对供样、筛选及完整色面逐像素结果。
报告 schema 为 296。
缺少末端过渡的测线必须位于原测线集合的一端或两端。程序从缺失测线采样域读到短轴 TIFF 边缘，要求整个
矩形的原 RGB 极值与实测外缘的同一固定颜色完全相等。每条实测外侧测线仍须通过双尺度有符号过渡，并连接
同一原外部与片基分量。由实际片基分量核验全部内侧测线的附着和三区域原场景。报告保留外部读区极值和掩码，
复验掩码与原外侧 RGB 测线的一致性。外部矩形按面积预付访问及峰值内存，掩码与连通计算同样在原预算内预付。
当原外侧测线均与到达 TIFF 末端的同色扫描背景吻合时，`native_terminal_exterior_prefix.py` 可读取完整
原短轴核验这道外缘。全宽最内侧接点须在原外面投影内，且逐原测线的位置须满足自身原区间。该证据可
用来复核历史成员使用的原生照片边序号。每个版本均以同一已证外边作为照片角色，或均把其内侧照片边
绑定到另一个序号时，记录该成员的具名物理反证。不同绑定并存时继续保留其解释。

`native_contact_separator.py` 以原查询内的两面及完整横向测线核验局部正宽片基。同一材料分量须跨越
所有原测线，在相同一段连续厚度内接到 TIFF 两侧。测量以两侧独立有符号过渡附着的唯一片基分量连接
原场景，保留照片内部与片基同色但未附着的像素。两侧宽缓面沿用原测线允许的缺口上限，共享边的每条
原测线均须与对应侧相连。两侧场景分量须分离，且各有三个空间区内位于材料核心对应一侧的原占据见证。
对侧少量原测线缺失时，可在已有两面原测量、共有核心和同源片基的基础上，追加两面的实测光学接面。
两侧分别在每条原测线附近读取同一片基到实际场景的三通道、双尺度过渡。已有原峰的采样须落在原区间内。
缺测线只在核心对应侧的原局部范围读取。狭窄核心另从整行原 RGB 核对片基及两侧真实外缘。场景读区按
实测占据在最小照片宽度给出的范围和同一源预算内扩展。报告保留各个原像素窗，重放核心、两侧场景、测线及
各侧双尺度 RGB 证据。该证明的权限限于具名接触解释的物理反证。
先执行原接触测量计划。仍未证实的接触可用同片带已直接测得的正宽暗分隔提供复测距离上界，
在剩余预算内核验新增原接面。同一原接面组合复用已读结果。共享面每条
原测线须重新验证有符号过渡。对面原位置全部具备时，双尺度过渡可由三个区各自的严格多数原测线
共同佐证，孤立缺口须受原上限约束，其余原坐标保留原观测。片基一侧沿原连续厚度抵达真实 TIFF
采样边时，另一侧仍须通过测得的有符号光学连接。完整双侧连接未通过后，在原余额内单独预付
实际采样边核验。原场景归属和工作量独立复验。

对面原过渡未能闭合、共享面有全套原测线时，可用读区之外已独立测得的同源片基色域直接核验两面。先核对
连到 TIFF 双侧的原 RGB 片基核心，再从必要色域掩码中选出唯一接到该核心的分量并核验完整色面。两侧各须
接到独立的三区原画面。每份成对接面须经自己的原测线窄条连到同一核心。双尺度内侧原 RGB 中位数须落在
片基色域，外侧两尺度均须超出原码值差门槛。已有共享面保留全套原测线，对面配对满足三个区域各自的多数
及原测线缺口上限。对面读区按最小照片宽度的一半预检。相位只消费该原接触的正宽材料反证。普通和开发
报告复验色域来源、核心与窄条连通、原 RGB 和已付费的颜色块。核心、局部筛选、实际完整色面和原接面
分别按像素、已选色面及可采切点付费。任一阶段缺证时保留原解释。

反证只作用于把同一条已登记边用于该 Contact 的解释。原解释账本和其余拓扑继续参与核验。两道独立
分隔均实测同一种精确外缘颜色后，`native_partition_exterior.py` 可从同源接点逐列核验已闭合相位的
短轴保护。只收紧连续连到 TIFF 外边的同色像素，保留实测边和与外缘色不同的全部原图区域。
每个读取阶段先在同一原图费用账本核验工作与内存。普通和开发报告复验
原生关联、已付费阶段和逐格固定窗口。宽高、内容保护与自动准入沿用整源合同。
终端报告重放从该阶段实际起点继承同一源池此前已付费的预检。早期分支只有测量费用时，以原工作账本
扣除已用预算，终端和接触证据继续按各自原图记录复算。

用户只指定一格且同一条直接原边兼有起止两种角色时，`native_single_scene.py` 可核查原画面在哪一侧。
在全部原测线上查找唯一一段逐像素 RGB 完全一致、长达格式宽度上界的区间。区间端点须在每条原峰的
物理域或其外侧一个局部核内。只有同一查询、原峰完整且同号的唯一接面可以使用这条证据。越过各原峰
保护带后，朝向画面一侧的局部核须逐像素逐通道比均匀区亮一个原生码值以上。
从整条登记内容中找出三区各有不同原父项的最前和最后两个采样列。补测要求跨度不超过格式宽度上界，
且跨度加上两端各一份间距上限后能覆盖格式宽度下界。六个不同原父项的原像素须分别通过二维纹理复测，
都在同一侧，最远一列须在原接面的可达宽度内。近侧三区还须在原解释和投影的完整域下一致反证
将画面放在均匀区一侧的角色。只有上述证据时，仅反证该接面的一种归属。
保留 TIFF 全域，无内部分隔。无纹理、纯色或指定多格时均不由这条规则推断空白、增减格数或授权出片。

若各测线接面内侧的局部核均完整位于近列之前，可继续核对从最早的核到最远纹理框末端的连续信号。
反向扫描按相反方向取区间。每对相邻位置都须有同一条测线的 RGB 同时高于均匀区一个原生码值以上，
且每个空间区都须有同一条测线在这两个位置逐通道严格高于均匀区。每个滑动宽核内，三区各须有
至少一条测线的逐通道均值高出一个原生码值以上。沿两列纹理框的中线各复读完整短轴原像素，与
长轴测线、纹理框的交点必须相同。两列、两侧须连到同色的精确 TIFF 背景，背景前缀末端距原测线
外侧的有向材料接面不超过一个短轴宽核。重合像素只核对一致性。

只有全部成立时才可用两端各自的三区原纹理反证其他直接边的起止角色。反证须在原边及全部关联变体
的完整物理域上逐区成立。两处短轴接点须都在原有长轴保护区内，逐列核对两侧背景时绑定两个接点，
各侧测量深度取较长前缀加原生保护带再加一行。沿用原有分区外缘、各成员重建和共同窗口检查，
保留所有偏离背景的像素、原生保护带、各解释的直接投影与标准投影。接点不授予尺寸或输出资格。

沿用原分隔规划和序号核对余额。C 个占用单元先付 `16384+512C` 次访问和 `16384+2048C` 字节，
保留 8192 字节。T 条测线共 P 个像素、六个纹理框共 A 个像素、F 条待查边、局部核长 K 时，
另付 `8192+128P+512A+64FTK` 次访问，保留 `8192+12(P+A)` 字节，暂存
`65536+128P+256A` 字节。报告保存原测线和六框 RGB、原父项及接面身份，按原内容单元重建，
黄金验证从原 TIFF 复读。追加连续性和两列短轴测量按两列共 D 个像素预付
`8192+128P+512D+64A` 次访问，保留 `4096+12D` 字节，暂存 `65536+128P+512D+32A` 字节。
预算不足则保留原接面方向。报告保存已读横线原 RGB 与两处接点，回放复算连续性、交点与接面。
报告 schema 为 302。

常规长轴或加入邻接约束后的长轴首次需要分区时，`template_phase.py` 仅交出一次原测量机会，
读取失败也计入。后一次新取得的分区传入后续精测，保留较早各轮原有的输入域与完整竞争记录。
`native_divider_ordinal.py` 可用同一原查询中成对登记的相反极性边和实测
片基颜色，核验贯通两侧的原图分隔。实际分隔数量须与已确认的格数一致，原场景须支持每个分区。
跨越分隔或无法归属的实测场景使此次证明不成立。首末分区延伸到真实 TIFF 边缘。对每个历史解释，只按原测线和
完整方向、位置域反证不属于该照片的边。分区不直接确定宽高或裁切范围。

进入原生分隔读取时，若跨高度暗带在三区均有支持，两面各自唯一对应同一原查询的三区直接异极边，
且原计划未覆盖其联合直线域内区，`native_strip_registration.py` 可安排整条片带复核。两边的原峰须分别
同号。只在规划读区时关联位置和方向，保留原位置、斜率、全部保护域与原竞争。沿用登记测线、
短核步长和片基条纹的二倍 RGB 中位数，按三区各自取逐通道中位数。侧翼间距取格式宽度区间中点，
各向半宽按最近步取整，未观测到两翼的端点不补值。各区域三个通道都比两翼低一个原生码值以上，
且平均亮度分别低于逐通道较暗侧均值的 1/4、1/2、3/4 时，检查三层闭合暗带。每层至少两步，
相邻层须一一嵌套。最宽层不得超过间距上限，最窄层须覆盖整个补读内区。各层和颜色来自同一批像素，
只用于调度，不增加独立票数、坐标或序号权限。整条曲线不使用任何候选位置或黄金坐标。

原计划与补读请求共同核对原片基色域。相邻读区 `[a,b)`、`[c,d)` 间的照片宽度须与
`[c-b-2G,d-a]` 有共同解，G 为单处间距上界。允许各处实际间距不同，此必要条件不授予 W。
随后仍逐道实测贯通片基和每个分区的画面。补读不会改变指定格数，未测到纹理不构成空格或漏格证明。
端部没有新的近端读区时，可复用同源、同方向、同查询、同轴和同尺寸的唯一完整外缘测量。
各成功片基读数须在同一画面连通分量上关联三区不同原父项，且每个原框和父项都属于对应端部分区。
仅当三区同时反证原角色时才排除该归属。局部补边在原唯一性检查后按同一测线、间隙保护和原完整域
复核拟补角色。跨越已证分区的补边不得重新绑定，宽度边对和分隔边对整体检查，其他候选仍保留。
历史集合逐成员重建时，首次局部补边及邻接传播后再次补全片基边对，都使用同一原图分区及原尺度的
半窗口保护。只否决当前拟补的跨区归属，保留原解释、原有绑定与全部竞争边。补边失败不使历史成员
自动出局。普通报告按原条纹、边对、终端与分区重放，开发报告复算成员和费用，黄金验证重读原 TIFF。
双面分隔取样只使用三区均支持的暗材料带。已有补充登记时仍绑定原登记。自由取样的窗口两侧须各有
至少一张最小宽度照片的空间，防止把片头当成片间材料。这个条件只约束供样，不改变端格截断或照片数。
只有一条内部直接边可供样时，`native_connected_divider_ordinals.py` 在原测线上一次读取全长的
完整短核区间。内部登记不足时，才核对靠近首末端的闭合片基段。N 格须恰有 N−1 道且至少两道，
至少一端不足一张最小宽度照片。间隙上限 G 取原间隙上限和最大过片量减最小宽度中的较大值。
两道相邻片基段按 `[c-b-2G,d-a]` 核对全片共同宽度，内部多余长段或端点未闭合均不能补齐。
原供样须唯一接回分隔，各道须独立接到同色精确扫描外域，每格须有三区画面且无未分配单元。
该证据只建立分区，不能直接确定真实端边或授权照片宽高。条纹按实际全长付费，K 段的端部规划
另预付 `8192 + 64K + 256N` 次访问与 `16384 + 256K + 512N` 字节，其中保留 `256N` 字节。

两侧原峰来自同一实际查询、同一测线序列且逐条负向进入、正向退出的完整直接边对优先，同级保持
原对比和身份顺序。测线网格可以由另一窗口登记。完整双面使用短轴过渡保护半径，其他自由供样保持
局部核半径。所有供样窗口须与实测内部接面落在同一段已测片基上，未闭合时不能用颜色相似性代替。

原分隔计划追加每材料带每条测线 32 次访问与 32 字节。选取颜色样本前按三维凸包至少四个平面预检
后续条纹测量的最低开销和共存内存。实测后仍按真实平面数完整付费。光学核验未闭合、同一读区需再查
栅格接点时，复用原像素、同一颜色域和全幅分类。栅格连通及两侧连接仍独立计费，新增颜色平面
计算量为零。报告按相同窗口、条件和费用回放，黄金另以完整颜色域逐像素核对。报告 schema 为 303。

分隔规划对原边、材料带和关联记录各预留 1024 次访问与字节，另按原边数量平方各预留 64。
整条读数沿用片基条纹预检。R 行、T 条测线、P 项原计划与补读请求的曲线阶段另在同一源池预留
`16384 + 512RT + 128P(1+bit_length(R)+bit_length(P))` 次访问和
`65536 + 256RT + 1024R + 512P` 字节临时量。终端复用按全部端部请求、画面单元、颜色读数和占用
单元各加 256 次访问与 512 字节。两轮排列各至多两项局部补边和一次独立宽度补边，每角色至多两次
分区检查，事前计入原序号核对额度。未完成整组核验时保留人工检查。
历史成员另在原共同输出池预检。分区数为 C、原始边数为 E、最大分区测线数为 T、角色数为 R，
首次补边预留 `C + E + 2R(32 + 80T)` 次访问及 `8192 + 128(E + T)` 字节临时量。
`local_partition_work_bound` 计入分区扫描；实际尝试补边时另计一次原边索引及每次 `32 + 80T`
的复核上界，包括被否决的尝试。邻接传播后的整组补全在原 `stock_band_completion_work_units` 中
计入同一预检上界。两次复核均不新增像素读取。

两道实测分隔确认同种扫描外缘颜色时，`native_partition_exterior.py` 可逐列核验短轴外域，并保护实测
边与无法确认属于背景的原像素。分隔颜色中位数在原边对两侧由物理间距上界确定的完整原测条带上读取。
局部读区须测到颜色段两端，真实 TIFF 边缘按源采样域处理，相邻读区共用原中位数。报告重放读区、
分区、历史解释和付费步骤。后续原生关联和连续性检查从完整工作收据扣除已用预算，黄金验证另从原 TIFF 复测。
实际固定窗口须通过每格内容、相邻照片和余量检查。

登记边对只限定分隔的原图读区。颜色段须闭合且不超过片间距上限。边对与实测片基色段至少共有两个
过渡核才登记，一组边对同时命中两段时不授予分区资格。每段只有一组完全落在段内的边对时沿用原读区。
存在部分相交或多组登记时，每段保留全部命中边对，在它们和色段的共同区间中央读取一个长轴局部核，
两端各保留一个过渡核。无共同读区时停止，不能按距离或模板选边。每道分隔均须以原 RGB 验证贯通，
色域索引与剩余像素分别在测量前付费。普通报告重建全部登记对、读区和掩码，并逐像素用完整色域复核索引。

由原边对登记的分隔读区内，若片基四连通分量已覆盖全部登记测线，首次未确认两侧扫描外缘，
且片基自身未完整贯穿短轴两端，可沿每条未找到接点的原测线向外复核至既有局部核上限。
只使用原读区和原片基分量，两侧都须测到独立的外域、双尺度有向过渡和全部中间像素的连续连接。
不能以截断扫描边沿代替光学接点，也不把光学连接充当精确的外缘颜色锚点。原完整贯穿分量沿用原权限。
对 N 个原像素预付 `4096 + 512N` 次访问和 `16384 + 128N` 字节临时量。原报告、原图重放与
后续竞争核验共同核对本次工作。分隔只提供序号证据，各解释的实际归属、保护范围与余量仍独立核查。
报告 schema 为 317。

`native_divider_leader.py` 对仅有两区直接暗带支持的原边对，要求另有唯一一条三区跨高度暗带，
两面各自唯一关联到相应原边，才调度原读区。所有已有三区读区继续参与。同一跨高度暗带的原测线
各在严格内部供样，半径为零。每组补读边对都须命中真实分隔，全部供样窗口须落在对应分隔的同一实测色段。
直接边支持区数和角色权限保持不变。分隔规划与整条曲线的补读共用上述原源预算。

全部原读区严格分离、有上述补读登记，且数量恰好等于指定格数减一时，优先复核完整片基分隔。
即使扫描端部不透光，也须核验原色段、全部分区和各区实际画面。没有实测扫描轨时，可复用原
光学检查已付费的片基四连通分量，要求它贯穿全部登记测线且完整覆盖读区两端的短轴边界。
不延伸掩码，不据此登记扫描外缘或高度。

`native_divider_stock_face.py` 只复核上述无延伸分隔上唯一登记的原边对。两边须同属一个原锚点查询。
受检一侧须为覆盖全部登记测线、极性一致的直接原峰。每条测线从片基读区到原峰外侧按原 RGB16
复读，两种核均须通过有向对比，并要求过渡保护带外每个通道的亮侧最小值比暗侧最大值高出一个
原生码值以上。每条测线的片基像素须与先前实测逐值相同。全部原峰内须有同一个像素切口，
且该切口的零斜率状态须属于原联合直线域。共同切口只证明接面，不收窄位置或斜率。
通过完整分区后，只有原序号、方向、同一伴边及三区直接证据一致且原判定仅依赖两区邻边的角色，
可凭自己的实测接面取得独立坐标资格。已有冲突、另一侧资格和所有历史竞争仍分别核查。
沿用原分区余额并预留后续核验。每侧读 P 个像素、可能 K 个切口、联合域 V 个顶点时，先付
`8192 + 256P + 128K(1+V)²` 次访问，保留 `4096 + 16P + 256T + 128K` 字节，另留
`256P + 512V` 字节暂存，T 为测线数。报告保留成功和无共同切口的读数，重放工作、配对、序号
及原生宽度归属，黄金验证从原 TIFF 复测。报告 schema 为 298。

**一侧角色不一致时的分隔复测。** 没有上述双面补读登记时，`native_strip_registration.py` 可用两区
直接暗带与三区跨高度暗带共同定位读区。两带在同侧须有唯一别名，另一侧的聚合边须保留独立身份。
只接受该锚点各一条带、四条不同原边、同查询同测线格点、两侧分别同号的原峰，且两侧各自的位置
与斜率联合域均相交。保留全部原保护域和原角色。按四条边的完整外包取带守卫的公共内区，
不得覆盖已有计划。补读沿用原供色、全带三层暗带及共同宽度复核。每个请求须独占一处原片基
四连通贯穿两端的实测分隔，不采用外缘延伸。未确认全部分区和各区画面时不提供照片序号。

接面复测仅适用于原生两区直接边及其三区伴边。按短轴宽核的最大内接奇数宽度，在全部登记测线
分别读取互不重叠的 RGB16 条带。从贯通片基至直接和聚合全部原峰共同允许的切口之外，保留长核和
过渡守卫，片基重叠部分逐像素一致。沿短轴逐通道取中位数后，每条测线均须通过上述双尺度、
全段明暗分离和有向突变检查。唯一共同切口的零斜率状态须同时属于两份原生联合域。
`wide_stock_faces` 单独记录这类接面，只能确认相同方向、序号、原边及伴边的局部角色。
两区直接支持数、原缺峰和完整位置范围不变，不给伴边授予资格。测量同源，不累加票数。
逐照片上下边界、竞争成员、共同窗口和整源安全检查仍由各自原流程完成。

设暗带数为 B，暗带、解析记录、已有计划及测线数之和为 S。增加读区前预付
`8192 + 512S + 64BS` 次访问、`16384 + 1024S` 字节。每对原边按联合域相交工作上界各项之和
加两边原峰数的 128 倍付费，最大暂存顶点上界每点 512 字节。宽条带接面以两份联合域的总顶点
数 V、原像素总数 P、测线数 T 和候选切口数 K 预付 `8192 + 512P + 512K(1+V)²` 次访问，
保留 `8192 + 16P + 256T + 128K` 字节，另留 `256P + 1024V` 字节。报告 schema 378 保存原条带、
半径、聚合身份与全部共同切口。普通报告逐项重放，黄金验证另从原 TIFF 复测。

低坐标端额外登记一组零区支持且材料相矛盾的直接边对，并有唯一跨高度长暗带同向关联内侧边时，
把首段读区延伸到 TIFF 起点。在所有原测线上，从同色扫描背景逐通道单调过渡到同一精确色值的片基，
平台长度须超过片间距上限。接缝须落在原过渡域内且不超过宽核，后一色段内端同时命中两份原内侧边域，
整体短于一格的最小宽度。只有完整登记恰好多一道且该道唯一对应上述接缝，才按片头核查。
至少两道保留分隔必须分别接回同一精确外域，首张的全部实测画面证据均须在片头之后。
复核前按原条带总行数与测线数的乘积 N 另付 `4096+96N` 次访问与 `8192+64N` 字节。
报告保留全部原色中位数及费用，重放首段与分隔关联，黄金另从原 TIFF 重测。报告 schema 为 295。

`native_partition_scene_inventory.py` 对完整原内容格先做几何分区，复读所有归属不明的格和每张照片
三个区域的代表格。代表格及其同区备选格均无实测画面时，只补读该分区该区域全部未读格。每个区域仍须
有原画面，未付费、跨区或未完成读数均不得用作证明。分区不产生照片边或尺寸权限。冲突的原测线组即使
数量符合也不能作为完整分隔组使用。报告保存读序和原颜色中位数，黄金验证从原 TIFF 重测。报告 schema 为 289。

整组分隔均接回两侧实测扫描外缘、全部跨界格已读且无跨界画面时，`native_divider_scene_pair.py`
可核验分隔两面的原图纹理。只处理唯一原边对，同一原查询的全部测线须先降后升，直接暗带至少有
两个区域支持，完整间距为正且在原上限内。分别从两边的完整位置和方向投影向照片内部读到间距上限，
避开过渡核。三个空间区分别按离边的距离、原格顺序读取完全归属的内容格。每格须通过二维结构检查，
所有像素均须离开原供样色域，在同列连通片基最高值之上至少一通道留出一个原码值，同时逐通道低于
两侧扫描背景下界一个原码值。两面共六格的内容身份均须不同。保留失败读数，任一面缺区则整对无权。

选择前和完整历史核验均用同一分区的原始画面。候选边在各状态中须同格、同角色、同一原观测。
同侧反证保留全部原峰、物理直线、位置保护及各绑定方向区间。对侧反证要求原锚点覆盖全部测线，
按最大允许宽度向两侧外推，合并另一端的原峰、原边和全部模型区间，另计两条边各自的全跨距倾斜上界。
接触或重叠关系不参加这种宽度反证。留出半个局部核后仍漏掉全部三区画面才可排除。
被投影移除的角色不代替现存角色。同源纹理不增加锚点数量或尺寸权限。

已解决排列且逐照片 Cross 成员完整时，只有两条长边均无绑定、无独立邻接修正的校准 Grid 格可使用
上述画面约束。实测三区须在本成员横向支撑域内，两外区的完整格分居参考线两侧。直线在参考线上
必须能包含实测画面。分隔前一格用三个格起点的最小值减半个局部核作为末边下限，后一格用三个格
末点的最大值加同一保护量作为起边上限，反向扫描按原图序映射。只与本格原起止联合多边形求交，
每格最多两次，原顶点上限不变。代表位置冲突、空集或超限均阻断该输出。保留直接边、跨轴保护、
原尺寸及完整成员集合，重算每份保护和共同窗口预算。

设内容格数 C、原带数 B、分隔数 D、测线数 T，`K=(B+1+D)(T+1)`。计划预付
`8192+128K+(256+32×bit_length(C))C` 次访问和 `16384+512K+768C` 字节。逐成员投影预付
`MAX_CROSS_PAIRS×(4096+64D)` 次和 32768 字节。A 像素的分隔按 `8192+64A` 次核算，
峰值另含 `16384+32A+128H` 字节，H 为横向像素数。色域有 P 个平面、内容格有 S 个像素时，
每格先付 `4096+(512+24P)S` 次，保留 `512+12S` 字节，峰值另含 `(256+32P)S` 字节。
逐角色检查沿用原额度。普通报告重放两面原格、读取顺序、投影身份和预算，黄金从原 TIFF 复测。
报告 schema 为 332。

单侧供样得到的光学分区若已按格数形成至少两道贯通分隔、全部分隔都有同色精确扫描外域锚点，
且全部原画面格均已唯一归属，`native_connected_partition_scenes.py` 可在同一对连通扫描外缘内
核查每张照片的前后画面。仅在没有原峰成对护栏、已读全片原格中位数的分区启用。沿用原轨迹的
完整采样块。片尾不足一块时，若两侧都连到最后一整块，向 TIFF 末端对齐再读一个同宽块。
新块的三条采样线必须全部落在余段内，两侧都须在原连通切点的相同深度测得同向跳变，
才可检查余段中的画面格。新块用各侧最深的
可见切点核验格子在扫描区内。重叠采样不增加独立票数，也不产生照片终点或源边裁剪权限。

每分区两端各按三个区域从外向内查找，避开分隔实测核心和过渡间隔。每区每端最多尝试原测线数个
内容格，同一格只读一次。格子须在原测线跨度内，逐像素满足上述二维画面与扫描外域分离检查，
同列须在每道分隔上都有连通片基，逐通道取所有分隔该列片基的最高值再做比较。中位数须与原格
读数一致。各格原身份互异、每张的前后两组严格分离且全部照片两端都齐全时，才可用于选择前和
完整历史的直接边反证。按实际方向和照片序号取同侧三格，核对原峰、位置保护、完整方向和全部
绑定变体。预留半个局部核后仍漏掉三个区域才排除这一角色。其余解释继续独立核验，原始账本、
宽高、固定窗口和自动批准条件保持。

分隔核心总像素数 A、原画面格数 C、两侧测量深度之和 R、短核宽 K、横向像素数 H、完整块数 B、
照片数 F。新增预检 `8192+64A+64C+(256+4K)R` 次访问、`32768+48A+256(H+B+R)` 字节临时量，
保留 `4096+16R+2048F` 字节。原色记录数 M 时另付 `4096+128M+(128+32×bit_length(C))C` 次
和 `4096+512(M+C)` 字节。每次原格读取含失败，S 像素、P 个色域平面计
`4096+64P+(768+24P)S` 次、`512+12S` 字节保留量及 `(384+32P)S` 字节临时量，并计入共存空间。
逐角色反证沿用原访问上限。报告重放尾块、原格次序和三区归属，黄金另从原 TIFF 复测。报告 schema 为 333。

**完整分区内的短轴原图格**（报告 schema 351）

无首带、分隔均有相同外域原色锚点、各格两端三区完整且内容格等长等宽时，在原全图短轴测线上
从两侧扫描轨向内读取同尺寸方格。格子必须完全位于本张照片两组三格之间，避开两轨的最深切点和
过渡间隔。每侧最多读一个宽核所容纳的整格数，找到首个通过者后停止。逐像素核验同列片基、
两侧扫描外域和片基色域，检查格中位色与二维纹理。只用于上文全图短边反证，不据此确定边界、
照片序号或高度。同一原格不能重复计票。报告按顺序保存每次读取的原色和结果，含失败格。

T 条短轴测线、D 个已确认分区端面、格边长 d、宽核 Q、每格 S 个像素、P 个色域平面、每角色原始
测量上限 R。最多 `M=2T×floor(Q/d)` 格。读取前按
`8192+128DT+M[4096+64P+(768+24P)S]+2R[512+128(T+M)]` 次访问预付读取及后续反证。
保留 `4096+M(512+12S)` 字节，另计分区临时量和 `(384+32P)S+512(D+T)` 字节同时存活量。
预检失败不追加采样，不据此排除任何解释。

**片基测线与分区内的位置重算**（报告 schema 353）

原分隔具有同色外域锚点、两侧连续扫描轨且每张照片两端的三区原画面均已确认时，
`native_cross_stock.py` 在相邻两格全部原内容范围之间复核已登记的短轴测线。读区以测线为中心，
宽一个局部核，须与对应原分隔核心分离。沿用原片基色域、唯一贯通分量、两端有符号响应及扫描
外域检查。读区和原分隔须接回同一外域，测线与原锚点分别位于两个实测贯通段内。

每条原长轴测线两边各加一个过渡间隔，在两个切面间复读整个窄带。端部横条须全属原连通片基，
每个位置须有严格多数片基像素，每条带至少有一条从头到尾不断的片基直线。中心测线的局部核、
宽核全部滑动中位色均须在原片基色域内，连接长度至少为宽核。报告保留尝试过的切面及连接原色，
重放核对两端重叠像素。只从全片短轴对照片域的支撑中扣除已证实的片基测线。上下共同测线、
可合用的两侧覆盖、单边逐格覆盖和缺边精修的对侧闭合须使用同一记录。保留原测线格点、成对方式、
方向、原拟合、全部定位和倾斜保护，不能把分隔直接当作照片边。独立的全片连续性仍按原合同核验。

原内容无未归属格且所有分隔两侧的测量范围严格分开时，`template_phase_output.py` 可在完整历史成员
的原局部投影中重算整格缺边的标定 Grid。限无已登记邻接关系、无独立端部限制、原直接角色已获权、
各实测边完整位置和各格原内容均在对应范围内的排列。逐格取完整分区及每条原测线范围的外包，
片头和片尾向外保留整套格距模型可达的最大范围。仅在未绑定边原区间越过分隔时，把各格约束
同时加入原联合求解，重新检查原角色、残差、片夹、边界归属、原生边与 Grid 的关系及逐格预算。
禁止事后截短保护区域。不能由此取得照片尺寸、推定相邻边或直接放行。普通报告重建分隔和
各成员的约束与费用，黄金验证从原 TIFF 重新测量。

原分隔数 D、短轴测线数 T、原长轴测线数 L、过渡间隔 g、宽核 B、色域平面数 P。
`A=(1+T)D+L(2g+1)`，计划预付 `8192+128A` 次、`16384+128A` 字节。切面沿用原光学核心计费。
连接总像素 S，切面与对应分隔核心共 U 像素，逐次预付 `8192+(768+64P+64B)S` 次，保留
`4096+12S` 字节，另计计划空间与 `(512+32P+64B)S+128U` 字节临时量。逐成员 R 个角色、
分区测线总数 N 时，另计 `C=512+64R+8N` 次及 `8192+64C` 字节，联合重算沿用原局部投影预检和额度。

**完整分区内的参考线与独立照片宽度**（报告 schema 354）

原分隔连通两侧扫描轨、每格两端均有三区原画面且无未归属格或扫描截断时，
`native_partition_anchor.py` 可回查有多个绑定的解释。所有变体须保持格数、方向及全部绑定，
被检边为原登记中唯一同身份、单角色、同向的直接相位锚点。禁止接续、附加支撑和位置修正。
在原图横向中线，合并全部物理线域顶点、原边、保护、绑定和模型区间。中线两侧各须有至少两条
原测线。将每对跨过中线的原峰按各自正负半像素的全部组合插值取外包，中线原峰保留完整区间。

本格同侧三个不同父项的画面格须都能参加跨中线的组合。逐对取每格全部像素单元范围，按对该解释
最有利的角点插值，跨组合取最宽松的界。起边不能晚于已见画面，末边不能早于已见画面。也可单独
检查解释本身要求的等距关系。限前一格同侧也是锚点、后一格完全未绑定、中间原边覆盖完整测线、
所有变体均无局部邻接、标定 Grid 仍以该边为锚点。此时三格同侧坐标满足两倍中格等于前后两格之和，
可用前后各三区画面界的平均值核验中间原边。与实测间距无关的其它排列不受此约束。扣除半局部核及
`1e-8 px` 后仍严格分离才反证，不产生替代位置或出片权限。

`native_partition_width.py` 使用已有的全条原色测线，按原图顺序核验前两张各自具有后续完整分隔的
照片。四处读区由各自原内容外包向外隔一个过渡间隔取得，按测量步长对齐。宽核遇到已登记分隔
或供色区时停止，至少保留一个局部核。四个读区及向内的三个宽核互不重叠。每个切面复核真实
RGB 与已存测线中位数，须有唯一连通片基、两侧同一扫描外域、覆盖全部原测线的实测横断面和
连续贯通的中线。全部测线在切面内的中位色须属片基。沿每条测线只核对向内两个宽核内第一次
离开片基的位置，局部核和宽核的中位色均须逐通道高于供色上界、低于外域各一个原码值。
缺测不补值。有效测线须过半且三区各至少两条，中线两侧各至少两个完整读区。

每条边在中线的位置保留整个切面至内侧局部核的范围，内界按所有跨中线有效测线的整条采样宽度
插值取外包。四个独立位置组成两个完整宽度，各自须收紧物理下界并在物理域内相容。共用供色只作
颜色参考，不增加边对票数。只向原共同尺寸证明提供 W，仍须有共同直接 H、每个存活成员自己的
资格和预算。共同窗口须另含实测接面范围及逐格全部原画面格，按原流程核验内容、整源判断和写出。
普通报告重建原峰、接面、成员尺寸和预算，黄金另从原 TIFF 复测。

分区数 N、变体数 V、原测线数 T、原边数 E、被检线域顶点数 L。除原单锚点预检外，多绑定预付
`64NV+8T` 次，每条参与边另计 `2048+8E+64(V+L)+64T²` 次，反证保留 `3072+64×原峰数` 字节。
全条测线共 R 个采样，宽核 B、步长 g、测线半宽 r、片基供色像素 C、色域面数 P、分隔数 D，
`S=4TB/g`。测宽预付 `16384+16R+512T²+64C+256D+4S[512+32P+64B+64(2r+1)g]` 次，
暂存 `32768+16R+256T²+64C+512D+S[512+32P+64(2r+1)g]` 字节，保留 `8192+1024T` 字节。
每个切面 A 像素，另付 `4096+16A` 次及上述暂存加 `128A` 字节，光学核心沿原合同单独预付。
共同选择另计每个历史成员 64 次。证据或额度不足时保留原限制。

**完整分区内的单锚点反证**（报告 schema 350）

两端三区原画面都已独立确认时，完整历史中只绑定一个相位锚点、且全部实际变体保持相同绑定的排列，
可回查两类原观测。有附加聚合支持的直接边必须找回唯一原记录，除支持标记外所有字段相同，并保留
全部原峰。纯跨高聚合边要求同一原查询的三个区域各有一个同向峰，各区全部贡献测线同向，序号与
坐标依次覆盖原查询。每个区域的峰可落在任一贡献测线上，所有位置取并集，整条聚合边只算一次。

将原峰、完整保护区、物理线域、各变体的绑定和模型区间投影到本格同侧三个原画面格。倾斜范围覆盖
测量角上限与实测斜率。扣除半个局部核和数值误差后三个区域仍全部漏画，才可反证这项排列。
报告保留原峰编号、三个独立场景父项与投影范围，按原登记测量重建。缺少证据、变体改变或费用不足
都保留原解释。此反证不提供替代边、尺寸、照片终点或输出权限。

照片数 N、查询数 Q、变体数 V、最大测线数 T、物理线域顶点数 L。每成员预检
`32(1+N+Q+V)` 次，参与复查时另计 `128(1+T+L)×max(10,V)` 次，附加支持按原记录数的 4 倍、
纯聚合按全部跨高峰数的 16 倍计入查询。暂存 `16384+512(N+T)` 字节，反证保留
`1024+64×原峰数` 字节，沿用完整竞争的总工作和存储上限。

**完整原图片头与扫描末端。** 正向、全幅单条扫描有至少三格、唯一原生片基供样边且全长片基带数
等于用户格数时，`native_scan_end.py` 可核验首带属于引片、末格在扫描终点被截断的解释。按原供样
窗口读其所在带。其它带在两端各去掉一个条纹步长，取逐通道横向中位数之和的宽核滑动积分唯一最低处
安排全宽复测。每道都须有真实片基贯通，第一道起全部接到同一对有符号扫描外缘，外域各通道与饱和
相差至多一个原码值。不跨越不透光区延长扫描轨。全部原测线均须对应入口和出口，入口外至少两通道、
出口外全部通道逐像素接近饱和。入口与片基前沿之间，扣除原峰外包和过渡保护后，最外两条原测线
之间至少一格最小宽度的连续区域逐行逐通道最大值不超过一个原码值。保存各行最大值、首尾原 RGB、
首带与其余分隔带读数、每面每条测线的原峰两侧读数。每面在两种尺度和所有测线上至少一个共同通道
同向变化超过一个原码值。触及源端时只比较实际可读范围，至少覆盖过渡核。各格起边还须独立覆盖三区。

首带之前不允许遗漏独立画面，首带起按全部内部材料墙分区，不准留下归属未定的画面格。每张照片
的前后两端均须有三区不同父项，满足上文的严格原图颜色、二维纹理和外缘条件。每端每区先读距离
该端最近的 T 格，再在该端半数内容格内按秩均匀取至多 T−1 格，T 为原测线数。已读格复用，前后
两组实际位置必须严格分开。不透光、低亮度和纹理缺失都不能单独排除空白曝光。

`template_scan_sequence.py` 对全部登记成员一起核验。即使从末道片基核近侧开始，计入全短轴最大
倾斜和保护宽度后仍放不下最小 W，才确认末格截断。仅绑定实测扫描出口的旧排列还要求原始与投影
的首格起点完整模型区间加倾斜外包均落在实测不透光区内，才能排除。原边跨区和切入三区画面的
反证保留原始、投影、原峰和方向外包。所有余下的有效解释须共用实测各格起边，仅末格未绑定的
结束边越出 TIFF。至少一轮来自保留原边的直接分隔重拟合，每格独立起边的完整距离域与过片范围
相交且下界大于最大 W。邻接重算可接受相同的未改动投影。各轮所有存活输入与投影均须对应最终
绑定。早期未投影记录仍核验原边，缺少完整证明时保留人工检查。各记录原片夹结果和完整模型区间
均保留。只有实测照片起边、材料墙与最小 W 独立证明的扫描截断可用于当前原窗口的可见域资格。
当前 W、Cross、边界和邻接须各自通过，逐格原始保护矩形须覆盖全部本格画面证据，末格保护与固定
请求框均抵达真实源端。保持全部预算、内容与两级 Gate。该证明不能转借给历史成员或共同窗口。

追加读数从原图测量余额预付。设全长条纹总采样格数 S、积分核长度 K、照片数 N、原边数 E、原峰数 P。
调度预留 `8192+(128+8K)S` 访问及 `16384+128S+512N` 字节。原边规划预留
`8192+128P+(128+32N)E` 访问及 `16384+512(P+E)` 字节。原峰两侧读数 A 像素、外域 B 像素、
不透光区 C 像素共 D 行，读数预留 `8192+512A+32(B+C)` 访问及 `49152+160(A+B+D)` 字节，
含 `16384+32(A+B+D)` 保留量。全幅墙、轨和纹理沿用各自原预检。首次歧义检查按全部投影记录
预付。当前输出另按全部历史记录 M、画面格数 F 和原角色单记录上界 U 计
`4096+128N+32E+64F+M(U+256N)` 访问及 `8192+256(E+M+N)` 字节。普通报告逐轮核对原图分区、
成员序号、实际绑定和当前资格。开发报告复算开销，黄金从原 TIFF 重放。报告 schema 为 334。

成对分隔的首末分区还可由 `native_divider_terminal_scene.py` 各复测一次。在原片间距上限内，
只有唯一的同查询、同极性、完整原测线直接边可安排读取。外侧逐行 RGB 中位数须在所有通道高于内侧
至少一个原码值，且至少一通道全程距饱和不超过一个原码值。内侧亮度仍在片基范围时不读密集掩码。
两侧实测色域的中点只检验有向响应是否落在每条原测线的完整过渡域内，不提供更窄的坐标。
分区内三个空间区的原内容格须来自不同父观测，整格逐通道高于片基上界、低于外域下界各一个原码值，
并经同一四连通分量接回三区的内侧原测线窗口。竞争角色原始和投影的完整位置、方向域均须在三个区域
排除该画面才能反证。另一端未获证时保留其原保护区。每端先按横向中位数的实际采样量预付每像素
64 次访问，稠密读区按面积 A 与原内容格数 C 另付 `512A+192C` 次访问，峰值和两份掩码计入原分区预算。
普通报告重放逐线读数、掩码、原始成员和分区。黄金验证另从原 TIFF 逐项复测。报告 schema 为 294。

分隔读区不足，或仅有未登记的边对且没有可供取色的暗带时，使用同一条连通分隔测量路径。
在原计划额度内按原规则只筛选一次供样带，要求暗片基得到三区支持、间距区间为正且不超过上限。
已登记边对和截断端部的优先关系不变。取色前确定唯一路径，读数失败及预算不足均不改走另一条路径。
`native_connected_divider_ordinals.py` 可从唯一一条贯穿原测线的内部
有符号原生边，在各条测线的暗侧量取片基颜色。供样读区须全数属于同一道实测连通分隔，并接近原接面。
原登记条带用该颜色在可容纳两侧照片的内部范围核验整个片基色段，同读两端的整格以核验色段闭合。
每道分隔读取同一色段的有界核心，供样分隔的核心须容纳全部原供样窗口。每个实测核心须接到同一对连续扫描边轨，
分隔数量须符合已确认的格数，所有核验的原场景均须各归一格且支持每个分区。首末分区保留至真实 TIFF 边缘。
该分区用于原生边的照片序号核验及人工检查提案的逐格覆盖比较。宽高、短轴、首末实际范围、内容、固定窗口余量和两级 Gate 分别按
原流程核验。所有供样、分隔、边轨、场景和关联先由同一长轴竞争账本预付。普通与开发报告复算全部读数
和费用，黄金验证另从原 TIFF 复测。

原生片基分隔的两面随测线偏移时，使用原登记的逐线分隔区间规划同一分区证明。完整区间组须分别
覆盖每条原测线，按确认格数形成互不重叠的分隔读区。拟合线只定位原读区，由内部分隔的完整原色
供样和实际贯通材料确定分隔。每条原测线及供样窗口须命中对应的同一原片基分量，在连接到扫描
外域前完成核对。每道分隔仍须接到同一对实测扫描轨，整段已读原场景须在分隔之间各归一格。
原分隔区间、色样、连通域、实际扫描轨及场景归属均由普通报告重放，黄金复验对应原 TIFF。
逐线规划与成功返回的原边和测线账本共用原长轴竞争额度。规划表释放后只保留所选读区及原测线。
局部核验按原区间在核心内的真实长度计费。报告 schema 为 272。

按原像素片基供样形成的照片序号分区，若原光学接点和扫描截断接点均未闭合，可在已付费的片基
核心原图上复查一次。只对原小范围内没有接点的侧面，从已连通片基向 TIFF 外侧查到局部核长度，
不扩大过渡间隔或允许连接的最大长度。所有外向像素与片基的颜色比较、两种尺度的有向响应、
连续成段的双侧接点和每个中间像素的原始连接复核仍须通过。不能用新位置改写原供样、推断缺失
扫描外域或跳过整条片带的分区和场景归属。复查前在同一源池预留 `4096 + 512P` 次访问与
`16384 + 128P` 字节，P 为当前核心的像素数。失败同样记录 `stock_optical_bridge_recheck`，
余量不足时不复查。报告与原图重放共用此规则，报告 schema 为 307。

`native_guarded_divider_width.py` 可测量由四道彼此独立的实测片基分隔界定的两格完整照片宽度。
各接面在原片基列内复用同源两尺度供样，结合原直接边、已有登记关系和全部有符号原测线核验。
同源直接边只有原测线严格包含、物理证据组相同且原位置包络完全容纳时才共计为一面。
已有唯一登记的跨高 aggregate 可核验对应直接边的同一接面，所有原直接测线仍须通过。
按原分隔顺序安排成对读区，各宽度沿用原直接边的完整位置区间。普通报告核验登记、原测线、宽度与
付费账本，黄金验证从原 TIFF 复测。追加读数须保留原照片序号检查所需预算。共有 W 仍须逐成员接受
原生资格、独立 H、完整窗口、内容及余量检查。报告 schema 为 273。

`native_guarded_divider_scenes.py` 在两道已证分隔之间独立核验内部照片的原始场景。每个候选格须离开两道
分隔的完整原读区与宽核余量，并处在两侧连续扫描轨及原测线之内。源 RGB、二维纹理和三区归属均须通过。
场景在每侧各按原图位置顺序读到一份三区证据，单区候选数最多等于原分隔测线数，所有原读区随报告复算。
只在完整历史核验阶段使用这些内部场景。原登记及其实际变体保留同一原边，全包络与三区场景均矛盾时，
此成员记为物理反证并保留原历史记录。原首末格证据、早期候选选择与输出资格各沿用原合同。

已绑定的原生直线也可与本格的三区实测场景交叉核验。只检查前述物理核验及未绑定格核验后仍有争议的
历史成员。每一变体须保留同一直接边、参考测线和完整物理域，全部原峰与测线须可回查。带接续约束、
缺失原线或改变归属时保留该解释。按所有原峰各自的原测线、原边保护域、物理顶点、各变体的绑定与模型
范围取并集，角度至少覆盖完整可测方向，并包含实际斜率、位置偏移和过渡保护。该并集投影到三区各一个
实测场景格的完整横向范围后，若同一侧在三区均排除了本格的画面，才记录一个带原身份的物理反证。
画面读数仍须通过原 RGB 及两个尺度的片基排除。此项只检验已经直接绑定的边，不推导其他边或照片尺寸。
原场景分组保留各格首末坐标以排除无须投影的检查。变体、原峰、顶点及场景的投影在完整历史剩余额度内
预付。普通报告核验原登记边、峰、序号、保护量与原输入包络，开发报告重放全部变体。报告 schema 为 287。

若直接边后来附加了聚合支持，三区反证须先找回同一来源唯一的直接测量。除测量类别及支持编号外，
其余字段须与原记录逐项相同。新增色调角色、宽核支撑、连接修正、原峰或保护范围变化均不能借此
排除历史解释。投影使用原记录，聚合支持不增加证据数。按原记录数 N、该边的原峰数 R、测线数 T、
直线域顶点数 P，从原成员余额另预付 `4N + 128 + 16(R + T + P)` 次。普通报告仍直接按原测量
校验，开发报告另从附加支持后的绑定重算来源和开销。报告 schema 为 343。

同一原分区已独立量得宽度并支付原 RGB 场景读取时，完整历史核验也可检查两端在所有实际变体中均
未绑定的格。按完整 W／pitch、同一变体各累计邻接差、原边区间和物理角度界将各锚投影到原场景格。
保存的模板范围与所有锚的投影取并集。只有该范围的一侧在三个原空间区均越过同时已证实的本格场景，
才记录该成员的物理反证。照片格数、原格身份和付费场景不变。报告引用同一原锚和原 RGB，开发报告重放
每个历史成员的完整投影。原端点、Cross 和最终裁切继续使用各自权限。报告 schema 为 281。

`native_connected_optical_terminals.py` 用同一对连续扫描轨的原 RGB 色域逐列核验片带两端，两个实测端部须各
接至同一对轨。整列确认的扫描外域可限定首末格场景读区。已有同源片基双面证明时，另用每条原测线的完整
扫描后缀验证原外侧有符号接面，保留原拍摄内接面及其间的实际片基。只有各原测线均命中已认证片基的外侧，
全宽扫描前沿亦在原投影范围内，才可在历史核验时反证借用这条扫描边的照片角色。实际变体须共享原角色边。
外接面及其核宽须位于原外侧测线读区内。向照片内侧延伸的片基接面框另有原读区，
全宽复读按两者的外包区间预付全部像素、暂存和保留费用。普通报告核对重叠处全部原测线及完整片基掩码，
黄金验证逐行块比对原 TIFF 全宽 RGB，包括测线之间和末块。独立照片端坐标仍按原准入核验。
报告 schema 为 274。

连续扫描轨、实测双端和各分区原场景全部闭合时，可以继续核验历史竞争的共同输出。`native_aperture_rim.py`
在相邻分隔的宽核外按原短轴测线复测实际照片上下接面。两侧均从实测扫描外域经片基连接到画面，并由两个测量
尺度检验。小断口须有两个尺度的原 RGB 连通分量跨过，断口原像素保持未知。分区内达到完整原测线的覆盖要求且
两侧测线形成物理直线域时，保留两侧完整误差传播得到的 H；多个不同分区同时满足时保留不确定性，暂缓共有 H。
这条整图路径用成对接点测量高度，未成对的原读数继续留在报告，完整画面保护由独立源测量核验。
同一原图已通过分隔接面量到两个独立完整照片宽度时，`native_guarded_raster_height.py` 可用其两道
守护分隔的原接点分别核验该格的上下扫描轨，并在轨内复测原片基和实际照片接面。重叠位置的原 RGB
中位数、片基颜色和切点检验共用数值，各有符号接点仍沿用自己的原窗口，局部连通逐窗复算。
原列与局部窗的重叠像素须逐值相同，实测内侧须与确认的扫描背景分离。全部可行的外部接点必须得出
同一原生内接面。成对测线核验覆盖，已测的单侧接点照常约束对应的完整联合直线域。
普通和开发报告重放逐原测线、局部轨与预算，黄金另外用原 TIFF 复读。共有 H 进入各历史解释的尺寸
相容性检查，继续逐成员核验 Cross、完整保护和窗口。报告 schema 为 278。

已独立测得 W 和 H 且各材料墙、原分区和终端闭合时，`native_guarded_source_protection.py` 在同一
原图测量预算内复用分隔的两侧接点，逐原列复测扫描外域。两端取全幅原前沿；内部可收紧的接面须覆盖全部
同侧原边及其位置和角度约束，无独立接面的一侧保留原分区范围。被分配到本格的原场景及可能属于本格的
未分配场景均保留。普通报告重放已付费的完整读区、原前沿、接点和保留区间，黄金复读原 TIFF。

同一道贯通分隔恰有一面通过上述完整接面核验时，可在对面原分区的每条测线复核接点。只读
原轮廓确定的窄带，沿每条测线的实际交点对齐；分隔两面之间至少保留两个完整读区半宽。
须有连续材料掩膜的接触和两侧多数支持，且同一原生边在三区的原始峰、联合直线域及已有接续
均与全测线一致。逐线核对三通道明暗方向、两种原片基参考半径和半核、全核的有向色差。
这些读数共同核实一个接面，不增加独立证据数。保留所有同侧原边的完整外包、全部可能场景，
向外覆盖未采样端点的最大允许斜率及过渡误差。只可收窄本侧，不能用复核结果继续证明另一面。
未通过或剩余工作不足时沿用原保护。重放包含原 RGB 窄带，黄金另从原图核对。

当且仅当首条或末条测线中有一条在画面侧缺少完整的半核读区，且片基到达读区该端时，
可在它与相邻测线的中点向下取整处复核一次。中点取材料掩膜最靠画面的一处接点，向片基
方向须有连续两个完整读区半宽。其余原测线须独立覆盖三区，全部可测接点及中点仍经过上述
连续性、颜色与直线核验。原格点必须在同一查询中逐条具备双尺度亮度与纹理方向一致的原峰。
缺口处的峰须在读区截断前，其完整物理区间与其他接点、同一登记边及接续联合域须有共同状态。
原缺口记为 `clipped_trace_cut`，原峰全部保留，超出实测接点的部分仍按最大斜率保护。
中间缺口、方向冲突或多处缺口不能改选测线，也不能据此取得新的序号或自动资格。

记 S 为原掩膜像素数，T 为测线数，N 为原图窄带像素数，F 为两个片基参考的面数之和，A 为
同侧登记边数，V 为这些边的过渡点与联合域顶点总数（含接续前后）。在原分区预算内预付
`8192+12S+128N+512TF+512(T+V+1)²` 次访问，保留 `R=8192+16N+512(T+A)` 字节，
峰值 `R+8S+128N+512TF+2048(V+T)` 字节，已尝试而失败的读取照计。
中点使用原掩膜，RGB 读数仍为 T 份，额外一维扫描和端点区间求交包含在上述掩膜和顶点预算内。

若同侧多条搜索响应的外包已越过原分区的保护线，且本格另一端和分隔对面各自有完整接面，
先完成原有接面和两翼核验，再用剩余额度核对响应归属。复用每条边在完整短轴上的原投影，
不重拟合。只有无接续、无聚合或额外角色、未参与本侧材料接面的直接原边才可判为对侧响应。
两侧登记标识须互斥。原峰须来自同一查询、同极性、测线唯一、覆盖至少两个独立区域；
每条测线上的原峰全区间均须在邻格分区的对应范围内，且比邻格场景外沿、对应分区端点和
全部对面实测接点都更靠邻格内部，至少相隔一个过渡间隔。

取短轴两端至最近测线的距离与最大半测线间距中的最大值，按最大允许斜率向外保护本格接点。
计入过渡误差后，待排除响应的全投影仍须与本格接点相隔超过一个局部核。其余原边一律保留
全投影。必须另过本格逐线连续片基、已登记原生边的联合直线域和双尺度原色核验，不能用中点
补缺。收窄量受所有测线上最小留边差约束，收窄后两格长轴保护仍至少重叠一个过渡间隔。
各格原始成员保护、可能场景、余量及否决均保留。不得用该读数补证另一侧、改变绑定或剔除排列。
原登记表不变，成功的本侧读数以 `opposite_response_ids` 单列与本格不相容的搜索响应；
普通报告重放全部关系和范围，黄金另核对原 TIFF。

每条登记边只缓存一个区间，复用原接面计划的逐边存储。令 K 为 1 加本侧测线数、两侧登记边数、
本侧接面数、对面接面与样本总数及本侧原峰总数。额外判定预付 `4096+512K` 次访问及
`8192+2048K` 字节临时空间。原色核验仍按上述完整轮廓预算单独支付，每道分隔至多读取一次。

对原已完整核验的接面，可逐条复核同侧登记边的额外角度外推。登记边本身须覆盖三区，
测线唯一且均在受保护短轴内，每个原峰须与同一个完整接面在相同测线上的实测范围相交，
联合直线域也须相交。保留每一原峰、接面实测范围、原位置与完整方向的全部组合及联合域顶点。
仅对额外搜索角度，取首末测线至短轴两端距离和最大测线间距一半的最大值 D。
短轴任一点离最近实测线至多 D，故给全部原峰及接面范围向两侧加上 `D·tan(最大角度)`
即可保护端部和测线间的外推。最大角度至少为 4°。带接续、缺测或不相符的登记边仍用原全幅外推。
每侧单独预付。设 T 条测线，A 条登记边共 P 个峰，F 个已连接接面，登记边与接面的联合域
各有 aᵢ、bⱼ 个顶点。令 `K=1+T+P+Σaᵢ+Σbⱼ`。每次裁剪只涉及一条登记边和一个接面，
按所有配对预留 `C=ΣᵢΣⱼ(aᵢ+bⱼ+2)²`，含两轴支撑，按平方展开在线性时间内计数。
访问上限 `4096+512(K+(1+F)(P+AT)+C)`，峰值 `8192+2048K` 字节，保留 1024 字节。
不新增像素读取或排列求解。
保护只限本格，保留全部可能场景和成员的原强制范围。收窄前的区间记在 `prior_normal_interval_px`，
定位时限制在原范围内，不把收回的空间加到对侧。

同一侧存在多条登记线时，不能把错开的峰当作同一条线。内部格两端均有完整接面或原测线
全部可读的有符号轮廓，且待复核分隔对面另有完整接面时，可复核多条线共同占据的过渡带。
原分区每条测线的两端位置各加过渡误差，只有全部组合均显示同侧偏宽才继续，收窄量不得超过
最小失衡量。待查侧所有原边须各自覆盖三区、测线唯一且在本格短轴内，原峰极性一致，无接续。
每条测线取分区切点加减过渡误差、全部原峰物理区间和全部已测接点的并包络，按源像素外取整，
两侧另加过渡保护。区间间隔超过局部核宽时停止。片基侧还须给对面留出独立读区和过渡余量。

沿每条测线在包络两侧各读一个局部核，两种片基参考半径分别以半核和全核复核。每种核下片基
的颜色距离须至多一个原生码，画面距离须比片基再大一个原生码以上，且三通道总亮度更高。
两种尺度只核实同一事实。全部通过时，把每条线按自身未测距离得到的最坏额外倾斜余量加到
整个过渡带，保留原生边全部位置与方向组合、联合顶点、各峰、过渡余量和所有可能场景。
此证据只能限制额外搜索角度，不能更改照片身份、合并边或获得新的批准权限。失败时保持原保护。
`flank_reads` 保留全部实际读取的 RGB、读区、标识和结果，普通报告重新计算，黄金复读原 TIFF。

每道分隔每侧至多复核一次，使用原分区剩余额度。设 T 为原测线数，A 为同侧边数，
K 为 1 加 T、同侧接面数及其样本数、A 及这些边的峰数和联合域顶点数。
计划预付 `4096+512K(1+bit_length(K))` 次访问及 `B=8192+2048K` 字节。
共读 P 个 RGB 像素，两套参考共 F 个面，另付 `8192+256P+512TF` 次访问，
保留 `R=4096+16P+512(T+A)` 字节，峰值 `B+R+256P+512TF` 字节，失败实读同价。

**分隔处位置与倾角同时取极值的复核**。只在上述两侧原色、对面接点、本格双端和完整过渡带
已通过时，才用这道分隔在原图上的连通片基另查额外投影。先保留按全部位置与方向组合算出的
限制 L。逐条登记边再取以下范围的并集，包括全部联合域顶点、拟合位置与完整方向的组合，
完整位置、有效位置、位置保护各与拟合方向的组合，以及上述全部原峰、过渡带和最坏未测距离
的外推。任一参考线在保护短轴外或缺独立位置保护、方向拟合时沿用 L。再保留过渡误差 g、
全部场景和最小失衡约束，只有偏宽侧从 L 向内仍能少留整像素时才复核，记拟用限制为 M。

设 D 为两端未测距离的较大者，角度上限 α 覆盖各边完整方向且至少为 4°。位于未测端的直线
到最近实测线时，位置变化至多为 D·tan(α)。从 L 到 M 再向照片内延伸 g+D·tan(α)，沿长轴向外
取整并两端再各加半个局部核。整个区间须在原读区内，离对面各条测线的范围至少 g。对首末
测线之间的每一个短轴像素，及每条测线从该区间至已核验片基侧读区的连接，逐位置滑动半核与
全核。每个窗口都须严格过半属于同一原图连通片基，使用 `material_mask_hex`，不含扫描轨
人工连接段。此项与两侧颜色核验合为一个事实，不提供新的边、格号或排列资格。断续、缺证或
预算不足沿用 L。通过时 `prior_projection_limit_px` 保留 L，不扩大对侧，全部原始成员、
角点、否决、余量与最终窗口仍须通过。普通报告重新计算，黄金验证从原 TIFF 重建。

投影与区间计划沿用上述逐边与逐测线预算。设原掩码有 S 个位置，扫过的矩形及各条连接
共 U 个位置，重叠重复计数。只解码一次已有掩码，以前缀和检查两种核，追加预付
`4096+8S+48U+512T` 次访问及 `8192+4S+48U+512T` 临时字节。每侧至多一次，失败同价，
原限制记在已有读数保留额度内，不增加原图读取。

`template_guarded_phase_output.py` 仅在余下历史成员均通过自身长轴、Grid、邻接与准入核验且只缺唯一
Cross 时启用。每个成员沿用自己的完整 enclosing support 集，按原 W/H 状态独立构造每种组合及全部
逐格预算。共同尺寸须经同一原分区的独立 W/H 和每个成员的原尺寸约束核验。固定窗口须覆盖全部组合和
本格原证据，在真实源域内均衡定位，再通过内容及整源 Gate。历史 phase 与 Cross 状态保留。
数值组合、逐格预算和峰值内存沿用完整历史核验的同一额度。报告 schema 为 282。

原分隔在多组已登记峰之间没有共同读区时，`native_raster_raw_guards.py` 可按原测线保留各个合法读区
及区间间隙。至多一道缺线可用同一登记查询中原有的有符号峰补足读区，所有可行补测窗口及峰身份保留。
同一个原片基分量须抵达两侧真实扫描外域，并在每条测线上命中合法窗口。逐线照片域可用完整原包络核验
历史角色，包括代表坐标落在整格包围框中的角色。已有两侧完整片基面的一格可独立复测短轴接面。缺线数
只比原允许值多一条时，在缺线和相邻测线的固定子测线上追加原图读数。缺线更多时，须至少有一条
原测线上下接点齐全，每个缺口都有对侧接点和本侧原图局部窗。先逐处核验原列的片基连接，
保留每处已验证接点。仍有缺口时，仅在这些原列两旁距原列一倍和两倍子步长处补测，子步长为
最小测线间距除以八向下取整，原间距之差至多一像素。N 条原测线最多补 E ≤ 4N 条，
补测前另预留 `4096+256(N+E)²` 次访问和 `4096+256(N+E)` 字节，原列与补测各自按原读取合同计费。
任何未付费的必要连接或测线均不能充当反证或完成高度。成对实测须包围原测线跨度的两端，
最大间距不得超过原测线步长，原有单侧有效读数继续约束联合直线域。共有 W 沿用独立尺寸合同。
全幅已确认的扫描外缘在原像素单元界截断，保留端位原内容及所有未排除的内部区域。
各组合保留原 W/H、原生包络及其诊断预算。在裁切窗核验前独立确定的共有 W/H 经每个原状态准入后，
以实际共同窗口对全部原包络重新核算每格预算。普通报告重放读区、原分区、补测与实际窗口，黄金复读原 TIFF。
报告 schema 为 283。

实测终端排除边缘伪分隔后，若内部分隔仅登记了一面，可接回唯一指向该原边的同号伴边。伴边须来自
同一原查询，逐测线位置区间相交。保留原读区、全部测线与原取样位置，沿用伴边类型及角色准入条件。
`native_connected_stock_face.py` 对这类单面分隔检查已贯通两条扫描轨的片基分量。照片一侧在全部
测线覆盖范围内须连到同一四连通外侧分量，且不能绕至片基另一侧。每条测线左右各取原过渡间隔
宽度，带内每列须有唯一相接位置，相邻列相差至多一像素。片基内部封闭小孔不能充当照片边界。
各测线均须有连续片基与非片基的同向阶跃，原列在两种核宽和两组独立尺度色域中均通过对比核验。
保留全部列接点的像素单元包络，逐线与原峰、原连接及两条原边的共同物理直线域核验。单面证明不能
补出另一面或独立确定宽度。关联预检按单面数、登记数和测线数预留，逐组按原掩码面积、列数、核宽和
色域平面数预付，失败原读数仍计费。普通报告重建连通分量与全部有符号读数，黄金复读原 TIFF。
报告 schema 为 286。

完整片基分隔可按同一原料样本复用颜色计算。只对样本覆盖的 R、G 高字节组合建表，
逐个原色域平面取该矩形最不利角点，求可行的 B 整数区间。再以包含浮点误差的完整平面复核两端；
只有整个颜色块严格在域内才可直接认定。域外键、边界和未证实的像素沿用原必要条件过滤及完整色域检验。
建表、临时内存、掩码及剩余像素按读数前的上界扣费。黄金验证逐块复读原 TIFF，直接用全部平面比对
完整掩码。光学补测按原区间内的整数切点数和每切点三列计费，核宽外扩的读取范围保持。

同一分隔两侧均有覆盖完整测线的唯一原边、各自的同向登记伴边和同一实测材料时，可用整个原读区
加测量保护核验历史角色。两侧不得复用原峰。只有同一测线的原峰、全域投影、连接约束和全部实际变体
均在保护区外才构成反证。高度测量沿原接面记录取分隔身份，未连通的读区不得补编号或跨原图借用身份。
扫描轨只缺一个内部测量格时，可复读该格全部原像素，校对原三条采样线的中位数，并要求上下两个
中央次序统计量在同一位置有同向接点，仍须贯通两端。上下轨均已闭合且每条测线有原读数时，可在
原读区内逐切点检查缺失的内接面。原列同一位置须有连续片基和非片基两侧，片基四连通路径须从所有
可行外接点抵达内接面且不得绕过切点。双尺度对比、原列与背景分离及全部切点的连续包络均须通过，
只使用原测线接回的路径须全部补齐后才重算联合直线域。联合补测路径另核验上述成对覆盖和全部单侧读数。
保留首次读数和补测原列、接点区间及关联列。

独立分区和实测高度已成立时，完整 Cross 账本中仍带有条件归属的外框只对共同窗口行使否决权。
须有完整登记、所有归属与局部精修闭合、无正式或条件 aperture 竞争组，且每个历史解释已有至少两种
无条件且获准的外框。仅用获准组合确定共同尺寸、位置和保护范围。每个有条件组合保留原序号和归属，
以自身完整投影、片基外缘和本格原图保护逐格重算实际共同窗口预算。任一组合放不下即转人工。
报告记录实际可行的起点区间，回放从真实源域和完整本格包络重建该区间。

同一通道内长轴拟合、格距权限、原扫描几何和 Cross 全部相等时只求一次投影，逐个历史身份重新绑定
并核算预算。设组合数为 N、不同输入数为 D、格数为 F，沿用完整历史总上限，计
`8192 + F × (8192D + 512(N−D) + 16 + 24N)`，全部组合含否决项，内存上界为
`4096 + (65536 + 20480F)N` 字节，另计逐格残差缓存 512 KiB。
增加的 `F(16+24N)` 覆盖成片时逐格两端定位、各组合及否决项预算与序号复查。
仅对单通道内上述共用外框的正式成片，原共同窗口和完整归属通过后，内部格可用两道独立分隔
复核偏宽方向。每端须有完整接面或有符号的完整轮廓，标识互斥。各端分别包住全部原测线切点
及过渡误差和所有有定位权成员的原始画面角点，沿用双端共同宽度的中心预测。仅减少一致指向
的偏宽一侧，保留全部强制保护、物理宽度、对侧和短轴。原提案不变。`measured_transport.guarded_contacts`
记录两端原标识组。最终窗口须逐成员通过余量和额外否决核验、重放原序号及区间，再以实际窗口
执行内容检查和整源判断。无法共同使用调整结果时沿用原共同窗口。
外框中心风险只复用上下位置与斜率完全相同的计算，原联合状态数保持。每格原图保护在生成和回放时已
逐一核对所有原内容格，选择时检查共同窗口包含该完整保护范围。跨过预检自身预算时，粗细边关联
不遍历输入、不登记未执行的访问。报告 schema 为 284。

原图分区先沿两端完整外边和两侧扫描轨取 RGB 范围。任一端超过一个通道的变化超出原码值容差时，
该分区无法建立外缘证据，保留周边测量费用并停止。其余情况沿用原条件，只有需要核对端部分隔时
才准许单通道变化。两端周边各计 `128 + 6 × (2 × 深度 × 轨宽 + 横向长度)` 次访问，保留
2048 字节。完整读区复用该范围并扣除已付周边访问。原图重放和普通报告使用同一计费顺序。

原登记分隔不足以计划整段扫描轨的测量时，`native_connected_divider_ordinals.py` 可以从按原图位置
排序的已登记暗片基内面安排一次新测量。独立片基搜索上界取名义间距上界与步距上界减照片宽度下界的较大值。
该范围只安排读取，不改变相位、边对或输出的间距权限。实测暗段须容纳两个过渡保护核与两个内部核，
读区在内部两侧各多量至多一个过渡核。供样须接回同一实测分隔，每道分隔须跨完整原短轴。
先由实测材料墙划分原测线范围内的全部内容格，再由 `native_partition_scene_inventory.py` 读原 RGB。
所有跨界或未归属的内容格都测量。每个分区的三个空间区按距分区和空间区中心的距离预先固定至多三个
原格，先读首格，只有首格未证实画面才读本区其余格。每个区都须有实测画面，跨界的实测画面阻断分区。
其余原格仍是可能包含内容的未测格，完整保留在原内容保护和 Gate 输入中。分区用于核验历史照片序号，
整格保护、W、H 及终端继续独立核验。报告保留供样次序、全量格几何、实测 RGB 中位数、读取次序及预算；
黄金从原 TIFF 复算。报告 schema 为 279。
实测画面直接引用原完整分区中的同一个连通分量和覆盖区间。只重建正见证索引，省去第二遍相同的材料墙标号；
跨界正见证和任何缺少独立区域的分区继续阻断。

长片头与逐格可见范围。仅当正向序列至少三格、按位置登记的供样唯一时，
`native_literal_stock.py` 才核对最先两处独立的有符号原边。扫描侧须覆盖全部原测线，画面起侧须
过半且覆盖三区。全部原峰方向一致，两个完整原区间之间须超过一张照片的最小宽度。原条带读区
向前延伸到 TIFF 起点，一次测完整段。两边间须有连续的同色片基。仅在最早可能的画面起点之前
留出宽核和过渡保护后，才另测一道片基连通区。它和全部内部分隔都须连到同一对扫描外缘。每个
原宽度采样单元取七条等距内部原线的 RGB 中位数，只建立一份有符号接点证据。两端核验整列 RGB，
保留从新增片基读区起点至末侧可见界限的各格完整分区，并按每一原列的扫描背景前缀与最浅连通
接点分别保护短轴。新增测量不确定张数，不给空白曝光补造分隔，也不改变任何照片的独立宽高权限。

仅对已独立选定的排列复核共同 W 推导的跨零间距。首张须绑定上述画面起侧，每格至少一个原相位锚点。
所有绑定各有直接权限，不能复用同一原峰，零位移的原物理域和各原测线的完整位置区间须在本格。
两侧推导时核对两张照片的外边。只有一侧推导时，另一侧必须是原测线全部同向的直接相位锚点，
推导侧仍核对同一格的对边。保留原间距域、两边身份、实测分隔和直接侧索引，仅在代表间距非负时
排除负间距。实测正间距边对的保护扩展到中间片基时，须核对同一分隔身份、两条原物理直线在
参考测线的完整投影严格分居片基读区两侧，扩展不得越过该区。原有保护范围完整参与初始核验。

短轴仍有不同照片边对时，沿用完整成员、局部细化、直接权限及独立 W 的检查。对固定窗口合并
原方案与实测可见范围，重算逐格余量，再经过内容检查和整源 Gate。普通报告重放原接点、扫描轨、
分区、角色和共同 W。黄金另从原 TIFF 重测。令 T 为原测线数，E 为原边数，R 为对应原峰数，
头部规划按 A=E×(T+1+bit_length(E))+R 预付 `8192+256A` 次访问和 `16384+512A` 字节。
令 N 为照片数，B 为原位置记录、画面见证、片基段和全测线有符号边数之和。分区与绑定预付
`8192+512(N+1)(B+N)` 次访问，保留 `8192+1024N+64F` 字节，F 为全测线有符号边数，
临时另计 `16384+512(B+N)` 字节。七线中位数沿用原扫描轨规划，按两侧采样单元总面积 P 加计
`512P` 次访问、`128P` 临时字节，保留 `16384+16P+256N` 字节。其余条带、片基核心、两端和
逐列前缀沿用原额度。报告 schema 为 331。

**实测邻边与单侧外推**（报告 schema 433）。上述长片头排列已独立闭合、短轴竞争与共同 W
通过原资格核验后，先合并原必要多边形与逐格实测范围。整组原有采样权限、余量均通过时，
才允许复核由共同 W 反推的一侧。另一张照片须在这处分隔有全测线同向的直接原锚点，
本格对面须有另一条直接原锚点。核对同一分隔的两份身份、非负间距、原物理直线、零偏移
和推算侧完整的有向 W 偏移。分区不得重叠，分区间隔须在片基读区内。实测边的完整参考
区间须在读区本侧，原物理直线全部顶点和拟合角度投至整幅扫描两侧都不能穿过读区另一端。

- 沿排列方向保留整道分隔、相邻实测边在整幅扫描内的最外投影、双方原位置区间和本格全部
  可行及代表角点，再向外多留一个像素。只限制推算侧超出上述全部界限的外推。原保护超出
  长轴源域时不动。保留原短轴范围，将截去的顶点沿长轴投回界限，与保留部分取凸包。
  保留原输出记录及独立分区，重新核对逐格保护、成片窗口、余量、内容和整源 Gate。
- 沿用原计算上限。N 格各有原必要顶点数加四记为 Vᵢ，全部原长轴物理直线顶点共 P 个，
  可行角点共 C 个。只为具备单侧实测依据的推算格集合 I 预付额外
  `4096N+256(P+C+Σᵢ∈I(2Vᵢ+2)²)` 次、`8192N+512(P+C+2Σᵢ∈I Vᵢ)` 字节。
  余额不足时仍按原合并范围核验。报告用 `signed_seam_checked` 记录是否获准复核，
  按原有额度重算准入、逐格投影与最终保护。黄金另从原 TIFF 复测。

**用户格数比实测画面多一格**（报告 schema 362）。正向长片头与至少两道内部分隔独立贯通同一对
扫描外缘、全段扫描只多出这一个片头段时，先保留用户指定的全部格数。只在有实际画面的分区内从
三区分别复核两端和内部原色。每个区域每端至多取 T 个不同长轴位置，同一横排只用一次。逐像素和
两种局部中位数须离开本片片基色域，且未进入扫描背景。保留未通过的读数。按末端向前，每两格
的见证须远到即使加上最大倾角与两侧保护，最宽照片也容不下。再从首个见证反推最早可能的起点，
到末张起侧的最远距离须小于再插一格所需的最小跨度。涉及重叠的排列不得借用此顺序。

仅补读末道分隔附近缺失的条带中位数。至少两个通道的接点须同时满足全部原测线、同号原峰与
同一物理直线，逐条带两侧约束后投到全高两端。最小正常步距加到末张最早起点，扣除半个局部核
和一个步长后仍须超出实测扫描末端。首格不登记画面见证，保留与第一张实拍照片相接的全部可能区间。
扫描可见界限不能截短原峰、角点、源外范围或原方案的保护，也不能充当照片的实测起点或宽高。
核对所有原始、投影、局部和重拟合状态。若最后一步可能缩短，普通顺序反证失效。此时只允许
按实测接触和最小整格宽度复核末端的两种归属，或对正间隙末边核验同一个未平移的扫描出口。
后者逐线要求片基连续，所有半核中位数均在片基内，原峰与进入连续外部背景的位置一致。
这些测量只排除不可能的绑定，不删空白格，不补造分隔，不直接授予输出资格。

**额外首格的共同输出**（报告 schema 363）。仅对上述完整分区，首格可以由扫描入口定位，或与
第一张实拍照片共用原接点。首格的正画面见证数保持为零。已拍各格仍须分别有三区见证。首格和
相邻实拍照片都不供尺寸样本。两道内部分隔之间的首个完整分区与末张各测一次 W，中间另一格测 H。
每张供宽照片的两端分别用来自不同区域、跨过中央参考线的两条原射线夹住画面，四端的八个父观测
全部不同。每条原射线逐像素与双尺度中位数通过片基及外域检验，且至少一个固定通道的全部原值
超过该通道片基最大值一个原生码。向内保留半个局部核，以测线区间所有角点插值求画面最小跨度。
两个下界须分别超过设计下界，区间相交，末格从分隔至出口的范围不得缩窄设计上界。两张照片的
完整宽度包络用于校准，固定代表值须落在两份测量和成员自身的过片约束内。

H 只取即使处于最小宽度和最大倾角，两个核仍在第三张供样照片内部的原测线。从每端连续的扫描背景
向内寻找完整片基，再量取上升到画面的台阶。进入片基前超过局部核的部分，逐通道中位数须更接近
扫描背景。双核、三区、缺侧相容性和未配对记录沿用原检查。各格共同保护两端之间每一列的可见
高度，包含分隔及空白段，外侧须已逐整列确认为扫描背景。局部 Cross 两组直接边对不等价时，保留
原竞争、全部成员与局部细化结果。局部线没有贯穿权限时不能作为全片边界。共同窗口须覆盖所有
可能的源内画面，局部边对的取舍不能减小该义务。

仅在成员自身的直接格点 W 相容、或唯一缺口为无法闭合 W 时才可使用独立测量。保留原 W 结论，
逐成员重建相位、邻接、片夹、源域和短轴。所有历史绑定都须在本格，同格末边即使被重拟合替换也须
有完整原物理域，连同位置偏移投到整个受保护高度两端，禁止越过扫描出口。合并扫描入口、全部原
绑定区间、实测可见范围和成员原裁切保护，再按固定尺寸重算每格余量。先验证全部存活成员独立资格，
再核对共同尺寸、窗口、实际画面见证和整源 Gate。普通报告重放原测量、原 W、各成员投影及费用，
黄金从原 TIFF 复核。该宽度依据不能单独授予普通相位或提案资格。

**保留额外首格时的内部推算边**（报告 schema 474）。`native_literal_stock.py` 在插入片头序号前
登记实拍内格原峰。原分区须有画面见证，原边完整位置属于该格，每条原峰来自同一查询、同向且
完整落在该测线的分区内。带汇总约束的直接边仍只登记原峰。登记序号加一，排除片头、与片头
相接的第一张实拍及末格。先通过原独立资格、邻接、全部存活解释和共同窗口，再由
`native_signed_seam.py` 复核两张内格之间的外推。不得改变原跨零间距的未确定状态。

- 仅复核代表间距为正且只有一侧按共同 W 推算的接缝。按新格号回查原分隔，两端须有独立的
  直接位置权限。邻格实测面须在全测线上同号，本格对面须保留另一组原峰。所有成员的原峰身份、
  方向、原直线、推算偏移、所属格和分隔须一致。按实测邻边与单侧外推的全高投影和一像素保护
  取外包，再保留所有历史绑定、分区、画面见证及两端射线。不能用最有利的一份替代其余成员。
- `template_scan_delivery.py` 在原始长轴保护正好撑满窗口时，才可减少该侧超出上述范围的
  整像素留白。不得超过每个成员代表及可行画面中心所允许的纠偏量，保留成片目标和另一端。
  先复用本格已核定的短轴，再把被截角点沿长轴投回限制线，不能缩短短轴。保留原必要多边形，
  重算每份余量、尺寸、内容否决和整源判断。存在额外位置、通道、截断或保护限制时不动。
- 设实拍分区数为 N，测线数 T，原边数 E，原峰总数 P。登记预付
  `8192+128N(1+T+E+P)` 次，保留 `4096+512E+128P` 字节，另付 `16384+256(T+P)` 临时字节。
  复核只用逐格扫描剩余额度。总格数 n，成员数 M，原位置、见证、射线、登记边和全测线边共 K，
  登记边的原峰及直线顶点共 U，原逐格投影计费顶点共 V。另计
  `8192+128K+M(4096n+128U)+256V` 次、`16384+256(K+U+V)+4096n` 字节。余额不足保留原结果。

测量复用原片基、场景射线和外缘，按两组射线各自数量平方、原像素数与片基色域平面数预付。
高度按内部测线数、双侧双核原读区、色域与窗口数预付，保留原片段。每份独立校准另计
`8192+1024R` 次访问，R 为角色数，保留原 W 及 `8192+512R` 字节。末边各原状态共 V 个顶点，
另计 `1024+128V` 次访问。完整保护沿用原凸包与窗口预算，所有费用仍受完整竞争上限约束。

复用原片基读数及分区索引，末面补读、出口核验、场景采样和分区登记分别在原生分区预算中预付。
末面按条带数、单元像素数、色域平面和原边多边形顶点上界计费。出口逐像素及滑窗计费。令 K 为
实际取样射线数、N 为用户格数，重排和顺序核验另付 `8192+256(K+N−1)` 次访问、`1024K` 临时
字节及 `8192N` 保留字节。逐成员反证计入原完整竞争上限，超额、未闭合或独立证据不足均保留竞争。

按原位置排序的内面在读取颜色前，先核对首项关联的每道直接暗带。全部登记的成对原峰须来自同一次查询、
同一测线。每对实测范围内，所有取样像素中心都须严格处于两边完整原区间之间。供样面须逐线同号且
指向片基，对面局部极性不一致时仍按完整区间限制取样，不提供方向或片基权限。未配对的测线不提供
间距证据，原供样窗口仍须全部接回同一片基。原序列全数保留，不能删去首项后用下一项证明片头唯一。
若不能确认首项，则在读取颜色前交给双面供样规划，已开始读图或预算不足时不切换。
令 K 为首项窗口数加所有关联暗带及其两条边的原峰条目数之和，预留 `4096+128K` 次访问和
`8192+512K` 临时字节，沿用同一原图工作池和重放检查。

无完整单面供样、全套逐线保护或已登记整轨内面时，`native_strip_registration.py` 可从同一原查询
的直接暗带取样。两面都须有原物理直线域，实测间距在正的可调度范围内，原配对测线覆盖三个空间区，
逐线核对负向、正向两次过渡。按有效测线数、对比下界及稳定身份排序，只读首项每条测线严格内部的
一个局部核。保留完整顺序和原 RGB，任一供样像素没有接回同一个原生四连通片基分量则失败。

倾斜的窄缝可能没有同时穿过全部测线的直列。对原有连续读区内每道 RGB 中位数曲线，在一个局部核
距离内寻找各线都实测到的同色区域。每个保留位置至少有一条测线直接命中。两端未闭合、位置不够、
分隔数不符且不满足下述复核、没有唯一供样归属或相邻实测区不能容纳同片共同宽度时停止。候选带只安排原图读取，
中心两侧各取一个局部核加过渡核，并完整包含供样。片基连通、两侧扫描接点及八连通照片分区全部
重测原始像素。搜索邻域不改变原图掩码，不给任何像素增加片基或照片身份。

**相近暗带之间的画面归属**（报告 schema 389）。正向片带有唯一的双面原测线供样，未登记端部
片基，全部闭合带均在原范围内且无超长段时，可复核多出的暗带。N 张照片须有 N 到 2N−3 道候选，
按源序分为 N−1 组。首组只有一道，其他组至多两道。同组两道中心相距至多一个可调度间距，
完整读区外包加两倍全高最大倾斜和一个局部核仍窄于最小 W。只安排每组第一道作为分隔的假设，
须保留原供样并满足原共同宽度预检。全部候选都要取得原生贯通片基与两侧光学外缘。任何一组
证据不足即整批放弃。后一道的像素仍保留在画面内，不能据此缩小保护范围。

在该假设的原始连通分区内，只从完全归属的格中读取画面。首张从第一道读区前沿减 W 上界开始，
其余从上一道读区末端开始。每段向前留半局部核，向后最多读一个可调度间距，完整格还须止于
下一道读区前半局部核以外。遇到双暗带，该张的证据必须完整落在两道读区之间。用全部候选外缘
的逐像素原色、通道差和双尺度下界排除扫描背景，复核原中位色、二维纹理、整格及中央测线与
三套片基色域的分离。按下文整格向中线的最大倾角投影和半局部核扩展，须有两条覆盖全部照片的
有序链，各链相邻格距离严格大于 `W上界/cos(4°)+1e-7 px`。两链不得共用原内容身份，同序号须
不同测线且格子不相交。从首组开始逐组核对，若把分隔移到同组后一条暗带，前后两格就会被并入
同一照片，超过最大可容纳宽度。每一处都须有上述两组证据。该证明只确定分区，不直接授予照片
边界、尺寸或出片权限。`neighboring_stock` 保存全部区间、采用的索引、其余墙原色、全部复测格及
两组证据。普通报告按原序合回全部读数重建，黄金验证另从原 TIFF 复测。

设 K 为带数、J 为供样窗口数、T 为测线数、C 为原内容格数、S 和 M 为所有墙总面积和最大面积。
计划预付 `8192+256K(J+K)` 次访问、两倍 `8192+1024K` 字节并保留一份。墙及分区按原合同计费。
外缘复核逐墙检查整段原色长度及字符，按原行距只解码两端的完整登记前缀。设各墙行数之和为 R，
两侧前缀共 P 像素，重叠部分各计一次。原色校验、逐行截取及全部前缀运算预付
`E=24S+128R+512P`。外缘和格序预付 `16384+E+256C(T+N)` 次，含全部锚点保留 `8192+4096N+2048K` 字节，另付
`L=32768+1024C+4096N` 及 `512M` 字节。复核格总面积 A、最大面积 B 时，额外颜色检查预付
`8192+256A` 次、`L+512B` 字节。原片基色域、整格读取及后续测线按原上界另付并保留前段存活量。

**整条亮度曲线与分隔间的颜色核验**（报告 schema 394）。正向单条 N≥4 格，未另立端面，
原有完整单边与配对供样都缺失，或唯一单边的供样窗无法落在原测到的任一合格内带时，可在
保留原失败证据的前提下复核。后一种情况直接复用原全长二倍 RGB 中位数，保留单边原色。
两个方向的局部核 L 与过渡步长 g 须相同，测线的横向窗口互不交叠。测量沿用原查询和完整源域。

只用原生直接结束边定位，允许带有原聚合支持。边须为下降、无共用组或连接约束，原峰均在
同一完整查询、同号且左亮右暗。该边离两端至少最小 W。在其原测线上收齐同查询、方向与
色调一致、原峰间距严格为正且上界不超过 G 的所有右方上升峰。G 为最大过片距离减最小 W。
至少两区有配对，且有同查询的登记起边。在下降原峰及所附聚合边、各登记起边的实测位置
核对联合直线域。所有下降峰及投影的最右端与所有上升峰及投影的最左端各留 g，交集须能放下 L。
只接受唯一这样的区域，任何边或峰都不因此获得新的绑定权限。

取该区域中央 L 对应的完整条带采样格，逐通道、逐测线最大读数作为亮度上限。沿全长逐格
取各测线 RGB 平均值中的最大值。按上限减二个、一个和零个原生色阶检查闭合暗带，最小长度
为 `2(L+g)`。每一层须恰好包含一个前层长段，保留中途失败的长段检查合并。最宽层不超过 G，
距两端至少最小 W，两侧各取 G 向上取整至完整步的亮度中位数，均须比最窄层中心两侧各
`L+g` 的全部亮度高一个原生色阶以上。满足条件的内带必须恰有 N−1 道，不选子集。原定位区须被
其中一道完整包含。相邻带中点间距须在格式过片范围内。各层只定位读区，不用于直接判定格序。

每道在最窄层中心两侧各读 `L+g` 的全幅原色。复算与原曲线重合的完整采样格，二倍中位数须一致。
各带取中心 L 处的原测线原色。逐道留出本带，仅用其他带建立片基色域。该带每条测线中央 L
所及采样格的中位色均须落在该色域内，且各窗均须接到同一真实四连通片基和两处扫描外缘。
合并色域只用来排除疑似片基的画面取样。禁止用自身颜色建立本带分隔或把重复读数计作独立支持。

沿用八连通分区与每格三区原画面复核。端部只在距首末分隔读区各最小 W 内安排复测。每个
分区的同一父项只读长轴两端的完整画面格。按最大倾角、最大 W 与半局部核保护，从两头
分别找两条覆盖所有照片的序列。四条序列均不得共用父项或画面格。内格另可保留两端其他
父项的已核实画面。沿用完整历史成员对持续绑定原边的反证，保留两端实际源域和全部相反证据。
该分区本身不提供 W、H、上下边、片夹准入或自动批准。普通报告从原峰、曲线、各带和画面原色重放，
黄金验证另从原 TIFF 复核。

令 U 为测量组、组内直接峰及测线、原峰表、序列边、原测线、全边表及其峰和直线域顶点计数
之和，T 为原测线数。定位预付 `8192+256U` 次、`16384+768U` 字节，每个待配边另计
`4096+64U(1+T)` 次。全长曲线沿用原计量，R 个步、S=TR 个采样格的复核另付 `8192+512S` 次、
`16384+256S+512R` 字节。K 道读区各 A 像素，中央原色共 P=KTL 个像素，预付
`16384+64(K+1)P²+128AK` 次，保留 `16384+2048K+512P+12KA` 字节，暂存另加
`65536P+128A` 字节。逐道留出时，中央采样格的通道数 D 与色域面数 F 另付 `8192+64DF` 次、
`8192+32DF` 字节。光学接点、分区及整格测量按原池计费。C 个待测格选两端另付
`8192+(512+32N)C` 次与每格 2048 字节暂存，J 个已证实格反向核对另付
`8192+512J+256N` 次，在原整格暂存上另加 `16384+1024J+4096N` 字节，保留 `4096N` 字节。历史预检每张每变体
768 次，另按原锚点和见证格计费。任一核验失败或超限均不使用部分分区。

**暗色扫描背景与中断的分隔**（报告 schema 398）。正向 N≥5，仅在已登记的整条曲线上有
N−2 道分隔、末端解释不成立且仅有一处能放入两个最小 W 时复查。其左右须分别有唯一的原峰
配对。按两处原色分别检查三层暗带，数量、顺序须与原登记一致，双格段按两次步距检查。
三者交集须容纳完整读区和各自的原峰取样窗。同一曲线的多次定位只安排复测。

- 完整分隔沿用逐道留出本带的片基色域。每条原测线的中央 L 必须过半属于同一四连通片基。
  每一侧每列都须找到该片基，首次接触深度极差至多 g。向外隔 g 至 TIFF 真边的每个 L、B
  窗口与向内隔 g 的相应核相比，三个通道均须暗一个色阶以上。内核每列、每个深度均须过半为
  该片基。只向扫描外缘补接分区，补接部分不供色。复查画面时沿用外缘原色和通道差的否决，
  各通道还须高于对应的最亮背景窗口一个色阶以上。
- 两道完整分隔中心的中点只安排一次宽 L 的全高原色读取。双格段须有唯一合格的直接下降边，
  三区原峰均与原直线域相交。实测片基必须自一侧最外测线连续跨过中线，至少三条原测线、
  两个区域，沿途每个深度过半属于同一四连通片基，各测线中位色均符合完整分隔的片基色域。
  双侧均贯通不能作为局部分隔。核须与原峰分离，保留所有更近的上升峰作为否决。两面同时
  通过明暗及至少两通道差异核验的测线须跨中线并覆盖至少两区，至少一处回升由直接峰支持。
  宽核峰只定位，不能重复计票或提供边界坐标。
- 两侧共同保留整个实测核。未测部分按距最近实测端的距离与最大物理倾角外扩。逐线反证
  仅在实际测到的线上使用局部范围，其余沿用全幅包络。分配画面见证时按整格横向跨度检查。
  只复测距原测线不超过 L 的各行两端画面格，保留实际坐标和父项，仍须取得四条完整独立序列。
  局部分隔不参与首轮择优。逐项核对完整竞争集合，不授予贯通墙、尺寸、上下边或输出资格。
- 沿用原分隔额度和重放。曲线有 C 个通道读数、K 道完整分隔时，复核另付
  `8192+256C+1024K` 次、`16384+128C+2048K` 字节，保留 `8192+1024K` 字节。
  面积 A 的每道暗背景接点预付 `8192+384A` 次、`16384+192A` 字节，保留 A 字节。
  局部读区面积 P、原测线 T、色域面 F，测量组及其直接峰、宽峰、测线、原峰表、序列边及其峰和
  直线域顶点共 U 项。保留量 R 为 `16384+24P+512(T+K)` 字节，计划付
  `16384+256U+384P+128C` 次与 `R+256P+256U+64C` 字节。核验另付
  `8192+128U(T+1)+128T(L+2g)F` 次与 `16384+1024U+256P+64C+128T(L+2g)F` 字节。
  片基分类另按原池预付，每个待选画面格另计 16T 次。超限不使用部分结果。

**分隔旁的画面与补边**（报告 schema 395）。四条完整序列以外，每张照片朝向片间分隔的
每一面至多用一个未用父项，从已证实的完整画面格向分隔复测半个局部核 h。首张只查结束侧，
末张只查起始侧。原格及所读区域不得与其他读区重叠。从原格连续向外，整行每个像素至少一个
通道超过片基下界，遇到首个可能的片基像素即停止。最外 g 行须独立具有二维纹理。连续部分须
离开扫描外缘色域，连同原格逐像素离开全部片基色域，沿原中央测线和最外 g 行的每条横线
核对全部 g、h 窗口。证据不足保留原格，成功时只用最外 g 行作为同一父项的见证。报告保留
实际原色，包括不连续处。分区有未归属或跨分隔画面格时，不产生这项反证。

仅检查同序号、同侧、无共用组和连接约束的直接原生边。原峰须逐条登记并与联合直线域相交。
局部补边只检验拟补的整条线，原始与绑定后的完整位置、保护区间、方向和联合域在见证格
整个横向范围投影后，若仍会漏掉整个见证格且相距严格超过 h 加 `1e-7 px`，不附加这条线。
原峰仍可参与其他解释。要排除已有绑定，还须保留各变体和每个原峰按完整方向独立投影的范围。
投影时已卸下的边只能解除它自身的反证，不能用来排除仍然成立的排列。此测量不能指定替代边。

令 M 为整格复测数加 N，Q 为选定面数，A、B 为各面原格加 h 行的总面积与最大面积，F 为
全部片基色域面数。复用相同父项、位置及中央线的整格颜色检验。另核对全部新增像素及跨接处的
完整测线。暗背景同距时取距物理中线最近的测线。记新增像素数为 E、原中央线加延伸及末 g 行的
像素总数为 R、色域个数为 K。预付
`8192+256M(1+Q)+1024A+(512+32F+96K)E+(512+96F+128h)R` 次访问，保留
`8192+2048Q+12A` 字节，另在原整格暂存上加 `2048M+4096F+(1024+64F+64h)B` 字节。
补边沿用每角色原测线投影预算，历史核对另按每面 `64(2+变体数+原峰数)` 次计费。

**分隔内的照片尺寸与扫描全幅保护**（报告 schema 396）。上述整条曲线分区已由全部墙和双向各
两条链证实、没有未归属或跨墙格时，可以独立测量内格。以下读数不增加排列或边界票数。L、B、g
分别为局部核、宽核与过渡步长。A 和 D 分别为 L、B 除以 g 向上取整，r 为不超过 B 的最大奇数宽度
的一半向下取整。每份复核使用宽度 2r+1 的原色，含中央 2⌊L/2⌋+1 和互不重叠的两翼。

- 取第二张及倒数第二张，各从两道实测墙中心向内读取。同测线各墙的完整采样格全部作对照。
  对照的全幅、中央与两翼各须过半为已证实的连通片基，且每步均碰到该分量。沿原曲线只核对距
  中心不超过 ⌈G/g⌉ 步的首次连续 A 步亮度超出全部对照一个原生色阶的上升。至少两通道有跳变，
  A 和 D 步均三通道同向，平均增量超过一个色阶，至少一通道持续高于全部对照一个色阶。
  向内 D 步全在本格且不进墙。中央须重现原读数，全幅与两翼相对各自对照在 A 步内均有严格多数
  变亮。所有尺度还须排除扫描背景。两张照片的正向读区分离，共用墙只作对照。
- 每张的测线覆盖三区，每面至少两个区域跨过短轴中线。按完整宽核两端组合向中线内插，向内
  保留 Ag，向外保留整道墙。取各对测线给出的必要界限中最紧者，两份 W 均须严格提高物理下限
  且区间相容。没有把分隔中心或亮点当成精确边界。
- H 只在第二张的保证内区读取。按最小 W、完整宽核及短轴半长的最大倾角漂移扣除两端，至少六条
  原登记线，每两个相邻原位置间固定加一个中点。宽核不得相交或碰到 W 的正向读区。两侧从扫描
  背景第一次离开的位置开始，在 A 步内须接上首段连续 A 步片基，核对中央和全幅原色。只检验距
  第一次离开不超过 2D 步的首次持续 A 步上升。全幅和中央亮度须逐步高于前 A 步的最高值及同深度
  各道墙的通道上包络均值一个色阶，两翼各有严格多数。全幅和中央在两步与 A 步均有相同的至少
  两个通道上升，一个持续高过两组对照。D 步均排除扫描背景。区间包含第一次离开至完整上升核
  的全部不确定位置，另计宽核的最大倾角漂移。
- 中线左右各至少两处上下成对，其中各有原测线。成对测量跨度至少覆盖原测线跨度一半。含单面
  读数在内分别核对两侧完整物理直线域。取所有成对跨度的外包络与物理 H 相交，下限须严格提高。
  上述 W、H 不授予局部边界坐标。每个成员自己的 W、片夹和外框资格仍各自成立。
- 逐像素检查四周。首尾各读 ⌈G⌉+2B，上下从各墙最浅背景深度减 B 至最深加 2B 检查内侧，
  从 TIFF 真边起核对全部背景。任一通道首次离开都须保留，再向外留 g。首尾按原测线间的每行，
  上下按实测首末各内收 2B 之间的每列，核实首次连续 L 个像素三通道均低于背景下界一个色阶。
  该段距首次离开不得超过 B，相邻段必须相交。每道墙每列的起点均在对应的外缘区间内，整段
  过半连回该墙。两格共同保留墙的全宽。每条边的背景与内侧掩码按原顺序保存。
- 仅在全部成员范围和投影完整、各自取得直接外框及相应光圈资格时，允许局部细化保持未闭合。
  首尾与内部至少各有实测绑定，所有绑定均有本角色权限，既无待补光圈角色也无待定外框或否决。
  保留每一阶段全部模型位置及实边在整个短轴的倾角投影，长轴另留半局部核。保留原角点和
  源外义务，逐一检查原始和追加保护的预算。共同尺寸须同时满足成员原尺寸域及两次直接测宽。
  对原图分区、四条链和追加画面逐一检查对应格。只有所有存活成员共用同一套固定窗并通过整源
  判断才出片。报告重放原曲线、原色、四周掩码及全部历史义务，黄金另从原 TIFF 复测。

工作量沿用原分隔额度并保留原角色核验预算，超限不提供部分尺寸或全幅权限。

- 测宽按 T 条测线、墙总面积 S、全部对照采样格 C、每格面积 P、每面步数 M=⌈G/g⌉+D、
  J 处复核，计划预付 `16384+128S+512((P+1)C+4T(M+T))` 次，复核预付
  `16384+512(T²+J(C+DP))` 次。暂存 `32768+64S+512(C+4TM)+128PC` 字节，复核另加
  `256DP` 字节及保留量 `8192+J(1024+12DP)` 字节。
- 测高计划按原线、墙、测宽复核计数之和 U 付 `8192+256U` 次与 `16384+1024U` 字节。n 条合并线、
  m 道墙、墙原色编码长 Z、每侧原色读区面积 Q、起点深度 O、步数 J、片基色域面数 F 时，
  预付 `32768+8Z+768(n+m)Q+64nO(2r+1)+nJ(4096+256F+256D)+1024n²` 次，
  保留 `16384+n(4096+24Q)` 字节，另付 `32768+2Z+512Q+J(512m+128F)` 字节暂存。
- 四边只查背景和同时查两种掩码的面积分别为 P、A，两轴长度和为 R，墙长轴宽度之和为 V，
  单块像素上限 K。预付 `16384+12P+40A+256R+64LV` 次，保留 `32768+P+A+4096m` 字节，
  另付 `65536+64K+128R` 字节暂存。历史沿用扫描外框计费，每版每角色另付 128 次。
  最终另按每份历史成员 `512(1+N)` 次及每个原始见证 128 次核对。

**暗背景下的完整画面保护**（报告 schema 399）。只适用于上述中断一处分隔、其余每道完整、
四条序列均成立的正向分区。局部片基仍不供色、不测尺寸、不填补上下边。沿用 L、B、g、A、D、
G 及最大倾角 θ，原有分隔角色反证始终用全幅不确定范围。

- 测宽固定用第二张和最后一张两侧都有完整墙的内格，两张必须不同。沿用全墙原色对照和
  双翼核验。首次持续上升若较缓，前两步须逐通道上升，从第二步起至少两个通道比起点高
  一个色阶以上，且同一局部核内须有同步三通道跳升超过一个色阶的步骤。仍只复核首次上升，
  所有面向内保留 Dg。两份 W 仍须独立满足原要求。
- 测高用第二张保证内区中与上述读区分离的原测线，不用补点。每侧从真边向内读到各墙最深
  背景加 4B 后的整步。首个连续 L 行、宽 `2⌊L/2⌋+1` 的原色块内所有通道均须超过各墙原测线间
  全部片基及两侧背景上限一个色阶。L、B 两尺度各通道均值均须超过该界且比紧邻外段高一个色阶。
  中心左右各至少两条上下成对，合计跨至少一半原测线范围。每对以两块内端距离乘 cos θ 再减块宽
  乘 sin θ，只用最弱下限收紧 H，任何下限超出物理上界均停用。此读数不给边界坐标。
- 首尾取 2B，上下取各侧最浅背景深度减 2B 作外部对照。核对每个像素和所有完整边长
  `2g+1` 的方窗。每道完整墙每侧从最深接点内进 g 读 B，选取内外最小反差最大的通道，
  内侧最低窗均值须比四边最高窗均值高两个色阶以上。首尾复核深度为 ⌈G⌉+2B，上下为各侧最深
  背景加 2B。从真边起保留三通道任一超出外部极值一个色阶的首像素再外扩 g，或所选通道
  首次超过外部窗峰一个色阶的完整窗外沿，两者取更外。若侵入对照区则停用。首尾在原测线跨度内、
  上下在首尾内收 2B 之间，逐行或逐列须在首次离开后 2B 内出现连续 B 个达标窗，邻线各段须重叠。
  每道墙每列须接到实测片基，起点不早于浅接点减 2g、不晚于深接点加 g，且至少覆盖深接点后
  g 起的 L 行。分块保留原图重叠区，边缘复用最近的完整窗。逐像素检查始终包含原边。
- 各格上下保护覆盖相邻分隔两端外扩 `L+⌈短轴长度×tan θ/2⌉` 的全部列。局部核须在同一真实
  四连通分量上，左右半核逐行各过半，连续跨过全部已确认测线。按两邻格最外可见行至连续区
  最远距离乘 tan θ 从核中线向两侧展开，并保留整核。两格共同保护此范围，完整墙仍整道保留。
  各历史模型和实边继续计入全短轴投影及半局部核，包括已解除绑定的原线。
- 每个存活成员须有秩三直接格网、独立测宽资格、相同且完整的原相位绑定、局部分隔对应的结束边
  和末边。局部分隔另一面不得以推算线充当锚。细化已闭合，成员范围、投影、角色、比例及各项
  余量均须通过。仅对 `pair_support_unavailable` 的相对两种单面光圈解释复核。原线缺全长投影时
  只接受完整模板域支持不足，须有本角色独立空间支撑、同一原观测以及至少三个照片域的支持。
  不为局部线补授全片权限。原两种方案各自保留全部角点和源外义务，两者及历史合并后的长轴保护
  均不得超出已核对的列域。整组共同尺寸、所有见证、固定窗和整源判断沿用原合同。
- 宽度沿用原计量。测高原线数 n，墙编码长度 Z，每线单侧面积 Q，预付
  `16384+8Z+256nQ` 次，保留 `16384+n(2048+24Q)` 字节，另付 `32768+2Z+128Q` 字节暂存。
  外部对照和四边检查面积分别为 P、A，各块另按 2g 行计重叠面积 E，完整墙总面积 S，源两轴
  长度之和 R，流式块像素上限 M。预付 `32768+36P+48A+64E+128S+512R` 次，保留
  `65536+A+8192N` 字节，另付 `65536+64M+256R+64S` 字节暂存。超限不使用部分证明。
  报告按原序重放局部连通域、原色、各侧极值与两种掩码，黄金验证另从原 TIFF 核对。

**扫描比指定片段长**（报告 schema 397）。沿用上述 N≥4 的正向分区、独立测宽测高和四条画面链。
最后一道内墙以外的读区必须长于最大步距加最大 W。扫描首尾均通过、上下检查未贯穿整个扫描时，
保留四侧完整读数，另查最后一格之后能否独立确认一道封闭片基。

- 只用已确认的内墙设定亮度上限。取各墙内完整采样格中所有测线的两倍 RGB 中位数之和的最大值，
  依次减去 2、1、0 个原色阶对应的六倍量。沿用三层不合并的暗带、两侧对照和核宽要求。
  外层宽不超过 G，最窄层中心与末道内墙中心相隔一个物理步距，核前留足最小 W。必须唯一。
  该带只定位。另读中心两侧各 L+g 的全高原色，重算完整采样格，核对既有内墙色域、四连通片基、
  全部原测线和两侧真实外缘。末墙不供色，不参与内格测宽测高。
- 上下连续暗段从首端内收 2B 查到末墙最后一列。保留从扫描起点至该列所有首次脱离的最外位置，
  再向外扩 g。每道墙上下各列的暗段起点均在实测外缘内，从该处到未补接片基首 B 列结束，
  原 RGB 均低于背景下界一个色阶。须在 L 内接到真实连通片基。首 B 内每个深度都有片基，
  首末两个 L 深度带的每列都有片基、每个滑动 L×L 方块过半。补接路径不计作原片基。
- 每格均须有原始画面且无未分配格。四条链的末张见证来自四个独立父区域，均在末墙前。
  末格原见证不得跨墙。墙后每个见证与两条正向链末张见证的长轴净距均须严格大于
  `Wmax/cos(θ)+Δtan(θ)+L`，θ 取最大倾角另加 1e−9 度，Δ 取两格短轴端点最大差。
  只把符合者另列索引，保留原始账本，末格仍需原见证。共同输出时用全部存活成员一致的模板
  重算并逐项对照，所有链、追加画面及其余见证均须对应原格。不得据此增减用户指定格数。
- `measured_profile_pair` 只补原 W 闭合缺失。无局部过片、无额外端点约束的秩二网格须仅绑定
  首格起边和第二格或倒数第二格末边，身份、顺序、位置与直接权限齐全。保留先前判断，用两个内格
  独立测宽的完整外包，固定 W 同时满足两次实测和各成员步距。原 H 必须包含实测 H。成员和投影
  齐全、无否决且短轴只缺物理分组时，允许相反两侧各有一条独立实边、由同一宽高比推算另一边。
  两种保护分别重算，保留所有原始义务和全幅扫描外包。每阶段实边含已反证旧边均保留完整倾角投影，
  校准前仅对无绑定、无局部过片的预测与其所属实测分区求交，代表位置须在交内。
  仍按原规定加半核，逐一验证原始和追加预算、全部存活成员共同固定窗及整源判断。
- 校准后按每份历史网格分别复核。仅上述秩二双锚点成立时，第二格起无绑定的起边相对首格
  起边、末边相对实测内格末边，都只相差格号差乘同一步距。共同相位和 W 在同向差中抵消。
  用完整锚点区间与有符号步距范围外扩 `1e−7 px` 后取原模型交集，须包含原代表位置。
  保留首格、原整域检查、全部原生边和外扩量。由本格两道实测片基的中心限定偏宽侧最多可收
  距离，另一侧不动。`template_strip_output.py` 为 R 个角色、H 份历史另计 `128RH` 次访问。
- 曲线标量数 P、原见证数 J、长轴长度 R、内墙数 m 时，预付 `16384+128P+512J` 次，
  保留 `32768+32R+4096m+128J` 字节，另付 `128P` 字节暂存。末墙面积 A、中心对照标量数 C、
  色域面数 F 时，预付 `16384+128A(m+1)+64CF` 次，保留 `16384+24A` 字节，另付
  `128A+32CF` 字节暂存。沿用原光学、色域、分区测宽及扫描历史计费，最终每个原见证另付 512 次。

**未贯穿的片间分隔**（报告 schema 391）。正向片带指定 N≥4 格，有至少两处已登记的单面供样候选，
无另立端面且原条带只测得 N−2 道完整内带时，保留全部内带，按原局部核与过渡核安排光学复测。
每道都须有真实四连通片基和两侧光学接点，原供色各窗须完整接回同一分量。按这些实测墙对原图
做八连通分区。仅当恰有一段读区可放下两倍最小 W 时，才可在该段检查距两端至少最小 W 的原暗带。
要求唯一一对直接和跨高度暗带。两侧各自的原生位置与方向联合域须相交，原峰同一查询、同侧同号，
每带的全部配对峰须在原测线上严格分开并覆盖三区。两带至少在两个区域有共同测线，重读交叠处
原色逐像素一致。每对原峰整个内部区间的 RGB 中位数和至少一处原像素均须命中已登记片基色域。
同一查询只计一次，断点不补像素，不生成贯穿屏障。

不确定范围同时保护给两张照片。每条成对测线取两侧原峰外包，按最大 4° 倾斜向相邻测线中点
扩展，首末补至扫描边缘。另在所有原测线和源两端保留四条边的完整位置、保护、方向和联合直线投影，
并入原峰，含未配对峰。每两处之间用上下极值各自的连线外包所有可能直线。完整保护取全幅极值，
核对具体内容格时用该格自身的完整横向范围，经过的每段均须计入。碰到争议区的原格重新读取，
有画面时整格扩大双方保护，不给任何一侧作独立画面见证。实测墙上的未归属格仍按原墙复核。

逐张三区画面和两套独立完整画面序列均须成立。以首末实测墙向外各移最小 W 安排两端读区，
有两张的一端移两倍。其间等分 N−1 段，只在各点及短轴中线两侧一个可调度间距内安排原内容格，
这些位置均不提供坐标或间距资格。沿用相近暗带的整格颜色、最大宽度和角点投影检查。内格还可
在每条内容测线距分区两端半核以外各补读一个最靠外的整格，已读格不重复读取。去除两组已用的父后，
每格两端各保留至多一个独立见证。与未贯穿分隔相邻时，须按最大倾斜与半核证明这个格和邻照
两组见证分别都放不进同一最大 W。仅以原分区和实测画面反证历史成员各变体中持续绑定的原边，
保留全部原峰、方向、位移和模型，按最大角度、最大 W 和两端守卫核验。测量不授予任一边角色、
邻接、端面、尺寸或输出资格。普通报告从 `tapered_stock` 原色、峰表和全部分区重放，黄金另从 TIFF 复测。

原材料、八连通分区、画面序列和整格颜色沿用各自工作池。令 U 为原峰、带及配对峰、供色窗和格数之和，
T 为测线数，P 为带内读数，F 为色域面数。预付 `8192+256U(1+T)` 与 `8192+(256+64F)P` 次，
每对直线按联合域相交上界的 128 倍、四边各按 `256(T+2)(32+原峰数+顶点数)` 另付。预留
`16384+512U`、每像素 `512+32F` 字节、联合域暂存及原读数。分区复核按原格数、各区测线数、
双格内原格数与测线数乘积付费。内容格数 C 时两侧搜索及去重另付
`8192+C(512+32×C位长+32N)` 次、`8192+4096N+1024C` 字节。历史检查在原完整竞争上限内按
每个变体每张 512 次预检，候选投影按全部锚点及见证数计费。任何一步超限均不使用部分结果。

**实测分隔在扫描内终止**（报告 schema 408）。正向片带缺一道完整分隔，供样来自两处以上
直接边对时，保留首份供样确定的完整曲线和所有 N−2 处读区。每份供样须位于不同的原带和原核内。
按原供样优先、其余按墙序合并原色，重新检查整条曲线。带数与顺序不变，每道核对后的范围须覆盖
原带且不超过可调度间距。原窗所有像素须接回各自真实贯通片基，逐点复核原色。供样不能选子集。

沿用唯一双格区和原直接、跨高配对峰。全部内部读区向两端各扩一个宽核，在首末测线间重读原图。
两种配对各自在三区都有整段落在同一四连通片基上的原测线，重读原色须相同。只允许直接测量
有一条最外测线整段离开片基。分量不能碰到读区长轴两侧，须在到达该测线前实际结束。保留全部
原峰与原线，另把最后仍见片基的测线按最大倾角一直扩至扫描外缘，整个不确定范围归两张共同保护。
终止处不补分隔，不确认正间距、边角色或扫描端。两组测量共用的像素只计一次。

按原分区核实每格三区画面。另沿短轴中心两侧各一个可调度间距，避开整道墙、争议区和半核，
以原内容格尺寸逐像素寻找两条独立画面序列。一个宽核为一批，保留相邻读区重叠像素并比对。
积分图只安排原图复查。每个见证须重算原生二维结构，整格离开片基和扫描外缘，中心列通过双核检查。
同格两处须测线不同、像素不交，所有见证接触的原内容父不能重用。逐批按投影上界顺序找可行配对，
两条完整序列都按原最大 W、最大倾角、整格和半核独立验证。再从末格反向检查第一条序列：
可用更靠后的独立原内容格补充同一张照片的画面证据，须避开已用两组见证和原父，保持前段可达，
与已检查后段充分分离，整条再验。未换的格不新增证据。只用于反证历次持续绑定且始终够不到画面
的原生锚点。存活成员仍逐份检查准入、尺寸、坐标、接触和输出保护。

沿用原片基、全条曲线、内墙、分区和原格复读工作池。供样与墙的记录量为 U、墙数 M、样本数 S，
规划和合并分别预付 `8192+128U(M+1)`、`8192+128S+64S²` 次。终止读区面积 A、原色域面数 F 时
预付 `8192+(260+64F)A` 次，含四连通片基沿长轴的完整像素外沿，保留 `8192+12A` 字节，
另付 `(512+32F)A` 字节暂存。
滑动批面积 P，掩码预付 `8192+192P` 次，保留 `2048+12P` 字节，另付 `512P` 字节及既有见证暂存。
掩码产生 Q>0 个位置时，在计算结构张量和排序前再付 `8192+64P+1536Q` 次。空批仍保留原色。
格高 h、宽 w、三组色域总面数 D、半核 g、已核实格数 J，每个待核实格另付
`8192+512hw+(256+96D+64g)h+512J` 次，未排除颜色按各色域面数乘像素数的 32 倍追加。
原格数 C 的反向规划预付 `8192+CN(512+32×C位长)` 次。完整重放同一读数、父关系和顺序，超限放弃。

**终止分隔以外的独立证据**（报告 schema 418）。在上述两组完整原图画面序列已经成立的前提下，
其余贯穿墙还可核实跨高度聚合的相位锚点。仅查正向、没有局部邻接调整的原排列，各版必须
绑定同一观察和同一联合直线域，没有位移、连接、宽边或补色。三区原峰须同一查询、逐线同号，
按原序覆盖相邻两格全部测线。任何共享画面格跨本墙即停用。保留每区所有可能贡献位置，
另在离参考线最近的实测像素两端投影全部版本的原位置、保护、模型、拟合范围和联合直线域，
角度至少覆盖正负 4°。整组原峰与完整投影都越过整道墙再加半个局部核，才排除把结束边放到
墙后或起始边放到墙前的解释。一组三个区只算一份证据，不授予另一条边资格。

独立测高只取两道完整墙之间的内格，排除终止处分隔两侧、带共享格的照片和端格。用分区
与两墙全范围外包、最小 W、最大倾角和宽核半径规划测线。原测线范围的前后各三分之一须
在同一短轴区内各有整块原图画面。复用本次片基与两侧的供色色域，按完整测线格一次安排
原测和互不重叠的补测。允许端点缺读，中线两侧各须有距中线超过一个过渡间隔加半像素的
原测上下边对。合并后仍须通过三区覆盖、成对密度、跨度、最大空缺及所有单侧接点的直线检查。
按原一致性规则合并所有合格内格的 H。该读数不提供照片上下位置、分隔符号或输出范围。

当仅供复核的保留子集虽有共同高度却无法通过余量，独立 H 可以启动完整历史集合的正式复核。
全部存活解释仍须分别取得资格并通过整组共同窗口。事后推算边缘的人工参考与片头、长轴参考
一样，只在生成后计入保留内存。报告重建正式判断时的实际父项，黄金另从原图复读。

沿用既有工作上限。N 为格数、V 为版本数、Q 为登记查询数，预检计 `64(1+NV+Q)` 次。
候选墙每次另计 `32P+128((1+L)(1+V)+T+U)` 次，P 为查询的跨高峰数与测线数之和，
L 为联合域顶点数，T 为相邻两格原测线总数，U 为未分配格数。测高复用既有读数与工作池，
每一候选内格按原测线数 R、原见证数 C 另计 `1024+64(1+R)(1+C+U)` 次和 `8192+512C` 字节。
超限、色域冲突或证据不全均不得选取部分读数放行。

**内格两侧一宽一窄的过片**（报告 schema 419）。上述独立高度成立后，尚未接触原图登记
事实的早期排列可按原始绑定各自重算。两作用域须具有相同模板、片夹范围、相位、排列方向、
邻接和源域。差异仅允许为新登记的测量、标定与原图分区。保留原始输入和复核后每个版本，
不能把一个版本的错边当作另一个版本的反证。

`native_paired_advance.py` 还可核对内格前方完整分隔与后方终止分隔。前方须为原片基供样，
供样窗都在同一对原峰之间，全部测线齐备，两侧均无竞争配对。后方仍须有实测终止分量和
原直接、跨高边对。三组来自同一采集查询，三区片基均通过。只在同一测线上相减，保留全部
共用直接原峰，包括片基已经消失的末测线；该处峰间的距离不能证明片基贯通。共用测线须
覆盖三区和参考线两侧。每一处前间距下限都严格大于后间距上限，四边完整位置在参考处也须
满足这一顺序。后间距原区间必须包含零和正值，负值照常保留。聚合边只作原图复核。

已登记成员仅在原标定格点求解冲突、原残差和双端准入合格、直接秩为三、前一格末边和后方
两边均为本成员的原图全幅锚点、内格起边未绑定时，按相同查询、相同格序与原权限重算一次。
两处关系均须保持名义，其他已测关系全数保留。取每条共用测线的间距差与四边完整位置导出的
间距差外包为 D。复用两列局部位移，前列取 D/2，后列为其相反数，和严格为零。只影响中间一格。
标定格点、逐锚点传播、可行域投影和来源 W 重算均保留此联动；同格内两边的位移相消。
四边原位置同时约束同一 W、步距和尺度，空缺起边不参与定秩，另由独立局部精修确认原观察。
该构造失败不排除原成员，成功也不确认正间距、相邻照片无重叠或短轴资格。仍需完整保护所有
原始和后续位置、共享争议区及其他竞争配对。

T 为原测线数，U 为 1 加 T、带数与各带原峰引用数。复用原色读数，预付 `8192+256U(1+T)` 次、
`16384+1024U` 临时字节与 `4096+256T` 保留字节。早期登记按原逐成员初次投影收费。
对有 R 个角色的内格联合求解，在同一次初次投影上另计 `1024+128R+8R(R+8)` 次与
`4096+256R` 临时字节。普通报告复核采集来源、绑定、测线差、位移和后续资格；黄金从原图重测。

**消失分隔的整幅共同保护**（报告 schema 428）。`native_closing_field.py` 复用上述两条画面序列、
同测线前后间距差与独立测高。正向排列中，第 k+1 道分隔消失且 4≤k≤N−3 时，取第 2 格与第 k 格
的四道完整片基墙复核照片宽度。两组原测线及全部搜索区须落在同一条已读剖面内，未定画面格
不得触及供样照片。原直接测宽与剖面测宽各自独立成立，跨组只合并外包络。原尺寸和合并后尺寸
均须落在两份剖面测宽和该成员原 W 域内。共同尺寸复核另保留每个成员原 W，按两组直接测量
的相容条件逐一复查。测高须落在原长宽比允许域和两种短轴解释允许域内。

- 从四边逐行读到背景首次离开并复核贯通分量。首尾覆盖全部测线，首次离开距相连主体不得
  超过一个局部核。上下须与原片基相接。每侧按最早离开位置再退回短核，逐格保留全片可见高度、
  原分区和未定画面格涉及的每一侧。所有格均须有画面见证。首尾保护到整幅实测界限。
- 只有先前已查明连续延伸的终边才可提供单侧格点上限。参考线处的完整片基矩形须在两边
  原区间内起止，宽度至少一个局部核。原终边上限与参考处直线域上限加半核的较大值至下一
  起边下限之间，须严格容得下横贯全部测线的实测片基列。仅在该格两边均未绑定、下一起边
  身份和位置吻合时，把上限加入同一次联合求解。复核全部成员，包括据此排除的成员。
- `template_closing_field.py` 只处理一个符号未定的间距。逐成员核对原两面、同一分隔带、
  完整测线覆盖、相邻四条实测边及其原区间，其余邻接和独立相位条件均须成立。争议域同时
  完整保留给两格。间距符号继续未定。短轴主解释须有三区单侧纵向支持和标定长宽比。
  仅当另一对局部线缺乏独立全长支持，且上下每个原峰的完整区间均严格落在同测线扫描背景内，
  才能排除这对线的全片外推。局部原峰全部保留。短轴成员搜索若触及访问上限，仍记录未完成，
  此时保护依据为独立的整幅扫描范围。不能把局部搜索当作完整枚举，也不能用它收窄整幅范围。
- 各版已绑定边均保留实测、倾斜投影、模型与代表，含已退出的原锚。仅当未绑定前版的相位、
  步距、邻接与全部代表未变，且能精确重建局部补边的宽窄两套区间，才把复制的搜索域与实际
  位置分开。原峰和可见带内的投影另加半个局部核。每格一次构造保护矩形，须包含原必要多边形
  和原名义四角。全部存活成员须各自通过尺寸、源域和预算，再验共同固定窗口及整源 Gate。

沿用原测量池、剖面测宽及局部求解上限。T 条测线、B 个剖面格、U 个未定格、M 道墙，复用
四墙原色，剖面准备预付 `8192+64(TB+U+M)` 次，暂存与保留分别为 `16384+64TB`、`4096+12TB`
字节。扫描长 L、短 H，前缀与后续总面积分别为 P、A，最大单侧后续面积为 D，原片基掩码
总面积为 F，各墙行数乘两侧各自背景深度跨度加局部核的总和为 J。整幅预付
`16384+12P+64A+256(L+H)+512N+16F+64J` 次，保留 `32768+P+A+4096N+256×短轴测线数` 字节，
另付 `65536+64×流式块像素上限+32D+256(L+H)` 字节暂存。R 个角色的单侧约束预付
`512+128R` 次，最终每成员另核 `128×(1+已测上限数)` 次。历史绑定、直线域顶点、测线和登记
按 `strip_work` 逐项收费。逐格重建共付 `8192+6144N+256×原多边形与矩形总顶点数` 次。

**保留未观察到画面的内格**（报告 schema 421）。`native_interior_order.py` 仅在正向 N≥5、
原片基至少有两处登记、实测 N−2 段且已有分隔方案均未成立时安排新读数。以原间隙上界和
最大步距减最小照片宽度的较大者为 G。恰有一个非首尾长段超过 G，长度在最小照片宽度加
两倍供样段长度至最大照片宽度加 2G 之间。供样必须全部来自同一普通段内核。取供样段长度
仅在长段两端各安排一次片基测量。两处均须独立复核原色、贯通路径和两侧扫描接点。
保留原段和用户指定格数。长段两端的读区不提供照片边界、间距、空白曝光或扫描终端证明。

- `native_partition_scene_inventory.py` 对分区中该格的所有候选画面和全部归属未定区域逐个
  读原图。该格有任何已确认画面，或与相邻照片有归属未定的共同区域，就停止这项证明。
  其他每格均须在三个横向区域确认画面。保留其他分隔的全部共同保护，不移入空格或丢弃。
- `native_neighboring_stock.py` 在每张可见照片的每列最多取首尾两个原始画面格，以两种尺度
  复核颜色。按 `native_terminal_strip_texture.py` 从两端各建两条独立序列，四条序列不复用
  父区域或画面格，同方向同序号的见证须异列且不交叠。把完整像素格按最大倾角 θ 投到中线，
  两侧各加半个局部核。相邻画面净距须严格超过 `Wmax/cos(θ)`。跨保留格的净距须严格超过
  `(2Wmax+G)/cos(θ)`，使两张相邻照片和最大间隙也容不下这一对见证。顺序和格数必须一致。
- `native_interior_pair_conflict.py` 逐版检查宽度、步距、间隙和实测分隔上界，有成对变步距
  时停用。仅反证各版持续绑定的原始锚点。计入全部位置、角度、原峰、偏移和模型全区间后，
  同方向两条序列在同一格均与该角色的最大可达范围分离才成立。跨高汇总峰须重新登记全部
  贡献测线，原区间在所有贡献位置共同形成一次测量，禁止把代表测线当直接读数。
  两侧画面均已确认的普通分隔可另行反证跨到邻格的边。逐测线保留完整原段及所有共享区域，
  直接边必须有完整原峰、同一无偏移联合直线和全部模型投影。区域汇总边还须核对三个原始区域
  及所有投影均越过完整分隔。如有邻接登记，只允许本处实测正间隙和其余名义间距，逐版核对
  两边原始锚点。保留格两侧均不使用此权限。报告按原记录重建，黄金从原图复测。
  这些反证不提供 W、H、短轴归属或保留格的保护范围。输出仍需每个存活成员独立获准并通过
  同一组固定窗口及整源判断。
- R 段、T 个供样窗时，计划预付 `4096+128R(1+T)` 次和等量保留字节，临时峰值按两倍计。
  原图、分区、筛选和光学接点沿用既有计费。筛选前 B 格另付 `8192+(512+32N)B` 次和
  `2048B` 暂存字节。对筛后 P 个见证另付反向 `8192+512P+256N` 次，保留 `4096N` 字节，
  除原活跃区外峰值 `16384+1024P+4096N` 字节。V 版的序列反证先付 `512NV` 次，每项可能
  跨墙直接边加 `64(1+测线数+峰数)(2+V)` 次。逐边检查全部角度，按全部登记点每点 32 次、
  实际投影点每点再加 224 次、候选格每格 128 次。登记暂存按实际投影点、两倍绑定数和单边
  最大点数之和每点 512 字节另加 32768 字节。汇总边按每条不同边对全部区域峰和测线各加
  64 次，每个绑定与测线组合加 256 次及 1024 临时字节。沿用原峰值、完整历史和整源上限。

**保留内格时的独立尺寸与扫描端点**（报告 schema 422）。两端的四条画面序列成立后，
`native_interior_size.py` 仅在保留格晚于第 3 格时，用第 2、3 格量宽、第 2 格量高。
前三处分隔不得有共享画面，第 2、3 格不得涉及未归属内容。不根据测量结果另挑照片。

- 按原行序重建片基交集，核对完整段，复用每条测线截至首次失败的原色中位数。仅补读分隔
  取样区、四个量宽剖面和第一处分隔反向剖面中尚未读取的原图位置。`native_profile_width.py` 沿用四面
  的有向过渡、独立见证及区间检查。计算外界时，长暗段的两个取样区都携带同一完整原段，
  不把探针位置当作边界。两份宽度均须成立并保留各自的不确定范围。
- `native_profile_height.py` 计入两侧完整分隔、宽度下限和最大倾斜，在确定属于第 2 格的
  范围内保留原测线，按宽核足迹预排互不重叠的中间和两端补测。中线两侧各须至少两条
  上下成对的测线，其中各有原测线，合计跨度至少为原跨度的一半。单侧接点也参与直线
  检查，高度保留全部成对读数的包络。两宽一高由正式共同尺寸检查和报告复算使用，
  不授予保留格边界、短轴归属或任何成员的输出资格。
- 尺寸成立后，`native_tapered_terminal.py` 在唯一的有向端点峰之后，将原两宽核的片基
  搜索距离增加 `ceil(G)`。所有峰的方向、原色、连通片基和四条序列的端格画面均须一致。
  中线两侧各取一个采样步长，要求唯一连续实心片基段至少覆盖一个局部核和两个步长。
  仅在各版不动的端点锚及全部原生和模型投影连同保护量均落在片基外侧时排除此角色，
  不由扫描端点推算画面边缘。每次检查 V 版、P 个原生直线顶点预付 `(256+32P)(2+V)` 次。
- 沿用原交集、工作区、原图剖面和端点实读计费。另按未归属区与共享格总数 U 预付
  `4096+128U` 次和 8192 临时字节。全部测线共 B 个行位置、C 个取样区、补读 M 处，
  每处 A 像素。选行预付 `8192+128(B+C)` 次及 `16384+64B` 临时字节。补读另付
  `8192+64B+M(128+64A)` 次，保留 `8192+24M` 字节，峰值在选行暂存外另加保留量和
  `M(128+64A)` 字节。高度计划按可测跨度除以宽核足迹向上取整再加一得上限 K，
  预付 `4096+256K` 次和 `8192+512K` 临时字节。报告保留失败读数并按同序复算。

**用两张实测内格复核稀疏排列**（报告 schema 423）。`native_interior_pair_conflict.py`
在上述独立宽高成立且没有待核的单格画面反例时，复用第 2、3 格的原图读数。只检查各版均无
邻接修正、这两格均无已绑定边且有同一实测锚点持续参与的原排列。两张照片各自的同侧读数
都要排除整个排列。只用实际见证的内界，起边须过晚或终边须过早。任一版的完整模型仍能
容下其中一处读数，即停止该方向的检查。

沿用各版全部原峰、保护域、偏移、直线及模型区间。逐锚点把完整步距和宽度投到两张照片
的同一侧，合并全部结果，再在两端各加全片最大长度乘以 `sqrt(1+最大斜率²)−1`。
含两份过渡保护量后仍同向分离才记录 `InteriorProfileConflict`。保留原锚身份、两处实测
和投影，不给缺失格补边。报告重建原映射和全部检查，最终保护仍需整组独立证明。
N 格 V 版筛选预付 `64NV` 次，B 个原登记点、D 个待核方向另付 `(256+384D)B` 次，
暂存 `32768+1536B` 字节，反证保留 2048 字节。原工作上限保持。

**第一处分隔两侧的画面方向**（报告 schema 424）。`native_interior_divider.py` 在前述
两宽一高均成立后，从第一处完整分隔中心沿两侧复核首次持续离开片基的响应。复用原量宽
读数和失败结果，只补缺少的原色块。每条测线均须在原登记贯穿段上确认连续片基，画面读数
须通过双尺度、中心与两侧色带检查。第一张照片一侧须覆盖三个空间区，第二张照片一侧须
覆盖全部原测线。仅接受一条未与其他边共用峰的直接正向边，所有峰须同源、同向，逐条包含
实读位置及完整直线投影并与该片基段严格分离。

- 只反证把这条边用作第一张终边的排列。各版本均须保留同一原始零偏移锚，接触关系须在
  两个角色使用同一锚。保留各版角色、模型、保护区间、全部跨中线峰对和接触另一侧的并集。
  计入保护量后仍完全越过片基才可排除。该方向证据不提供坐标、尺寸、空白格或输出权限。
- 令 L 为各取样区总长，N 为测线数，P 为 L 加两侧剖面长度后乘宽核列数，
  A 为单块像素数，E 为边数、峰引用数及直线顶点数之和。预付 `8192+128N(P+E+N)`
  次，保留 `8192+2N(1024+12A)` 字节，另用 `65536+256P+256(N+E)` 临时字节。
  对 n 个峰、V 个顶点、K 个版本、m 个分区，反证预付 `128(1+n²+V+K(m+n²))` 次。
  报告重放须复原补测顺序、原色、失败读数和唯一边身份。

**用横贯片基反证扫描端点角色**（报告 schema 425）。`native_interior_terminal.py` 仅在
内格保留、四条实测画面序列、独立两宽一高均成立，且仅一端有完整有向端点读数时，在另一端
从源边向内读取 `ceil(G)` 行。已尝试但失败的端点读数不能被覆盖。须有唯一整数中线，四组
端格见证均在读区内侧。设局部核为 L、宽核为 B、步长为 g。

- 逐列核对原色和通道差得到扫描背景的首次离开位置。两种核的外侧均值均须合格，邻列跳变
  不超过 g，全幅起伏不超过 B。从最深离开位置起取 2B 内的完整采样格。原测线、中线及
  横向每 g 像素的补测都须在同一连续段满足原片基色域。唯一共同段须在 L 内开始，长 L
  至 B，内端已闭合且没有扫描背景像素。
- 从共同段起点向内读 B 行。原色逐像素核对全部片基色面，须有唯一四连通成分横贯原测线
  两端，在每列都与共同段相交且不含扫描背景。共同段内端 L 行的中线逐像素连续，两翼各
  g 列，每行两翼各自过半，每列过半。再向内隔 g 读取 L 和 B，三通道都须离开片基且排除
  扫描背景。缺测或中断时保留原色，不能补洞。
- 仅以位置核对唯一未共享峰的完整直接边，原测线须逐一包含实际扫描离开位置、原峰代表和
  物理直线投影。单峰的方向不授予照片边资格。各版本都以未经位移的同一原始相位锚作为
  照片端点，完整原生域、跨中线原峰对及模型区间加保护量仍全部落在中线片基外侧时，才排除
  该解释。不得据此确定照片终止坐标、移动窗口或缩减保护范围。
- 设横向原测线跨度含两端为 W，原色读区含横向半核共 A 像素，F 为色面数，N 为测线数，
  U 为原边、峰引用和物理顶点的数量之和，`C=(ceil(W/g)+N+1)ceil(2B/g)`，
  `S=Cg(2floor(L/2)+1)`。预付 `8192+64(A+S)+128(BW+U(1+N))+16F(C+BW+2)` 次，
  保留 `8192+12A` 字节，另用 `65536+96A+64S+32F(C+W+1)+512U` 临时字节。
  只对原角色身份匹配者预付每版 128 次，全部未变才按 n 个峰及 V 个顶点另付
  `128(1+n²+V)` 次。报告按原色重放，独立核对端别、完整段与原边。

**防止局部补边重新使用扫描外缘**（报告 schema 426）。上述横贯片基复核成立时，另预付
`128(1+N²)` 次及 `512N` 保留字节，在原中线计算全部跨线原峰对及原生位置的包络。
保留端别、扫描坐标、直接边、物理直线域和逐峰身份、测线及区间。仅在原分区方向、格数、
首尾角色及上述原始证据全部相同时，`native_ordinal_role_evidence.py` 可拒绝新提出的局部补边。
补边须无偏移、无连接，原生包络、补边全区间及边的全部保护区间各加半个局部核后
仍须严格落在片基外侧。相切或证据变化时停用。已有相位锚仍须逐版核对，不能借此删除
原模型、推算照片边缘或获得宽高与输出资格。局部检查沿用每角色逐测线的原预付。

保留内格且有测宽对照与短轴测线时，共用原分隔读入时验证的 RGB 数组。测宽、测高、
首处分隔方向检查分别核对原切片，重放时也只解码一次供这三项使用。K 个取样区共 A 像素，
额外预付 `4096+128K` 次、`8192+512K+6A` 保留字节，原图视图也按完整解码计。
这三项不再各计整块解码，保留全部实际取样、通道统计、连通和原峰复核费用。

**保留内格的整幅保护**（报告 schema 427）。`native_interior_field.py` 只在上述四条画面序列、
两宽一高、单端有向接点和另一端横贯片基均成立时建立可见域。首尾用原片基接点向两边各读
两宽核。上下两侧从最浅背景前一宽核读至最深前缀后两宽核，至少读到每行首次片基过半的
局部核末端。这个核必须完全位于未经延伸的原片基列内、首条画面测线之前。全边逐像素保留
背景和三通道暗色掩码。按原 `_connected_contact` 核验从背景首次离开起一宽核内的唯一贯通
分量，首尾须分别连到原接点。上下每道分隔的每一行，从分量内首点到上述原核末端的每个
连续 g 像素窗都须为暗色。缺一行、跳过亮点、超预算或接点不确定均不授予整幅保护。

- 四边各取所有列或行的最浅离开位置并退回 g。保留全片可见高度，首末格保护到相应扫描端。
  内部全部保留原分区和两侧共享区域。未观察格还要保留整段长暗区，禁止将取样位置当作其
  边界。两侧原生边与该格 Grid 均须有独立、严格为正的联合间距。四条画面序列、原见证及
  每个归属未定格所涉及的双方均须完全覆盖。只有保留格可登记零个画面见证。
- `template_interior_field.py` 检查唯一已解的上下直接组合，保留未闭合的局部补测记录。
  成员登记、全部范围与投影须完整，两侧均有三区资格且独立登记。局部拟合的一侧必须跨过
  第 2 格全域，全部原峰、完整方向投影及该格原始必要多边形分别加半个局部核后，仍漏掉
  所有已确认同侧接点内的画面。另一侧须为直接原生边，在该格每条上下均有接点的原测线上
  均包含扫描背景首次离开位置。仅此时停止用这对线量高。保留原组合、原几何及全部投影，
  以该成员原 W、未使用这对线前的完整 H 域和独立测高重建。长宽比不得另有收紧或阻断。
- 逐版保留每条实际绑定的原生、角度、模型全域、代表及保护量。只有原锚后续变为同身份
  同直线的局部补边、最终已移除且中间未绑定版的相位、步距、邻接和全部代表未变时，
  可把补边时复制的搜索范围与实际坐标分开。须逐一精确重建窄、宽两份区间，保留原锚、
  补边实测区间和代表。其他已绑定模型不享有该权限。跨高汇总反证复核同一原分隔及全部
  共享范围，保留格相邻两墙不能使用这项权限。
- 全部存活成员均须通过同一原图整幅复核。共有直接边对和原图剖面边对各自须有两份独立
  测宽，跨组只取全部区间的外包络，不增加独立票数。两组包络的中心须互相相容，每个
  直接区间须与每个剖面区间相交，各剖面还须容纳直接组中心和最终宽度。共同代表仍须落在
  每个成员自己的有效尺寸域。初始窗口、重算窗口、追加保护及共同输出分别核算余量，使用
  原有固定留边和整源 Gate。报告按原掩码、原角色、实测尺寸及原多边形重放，黄金另从原图复测。
- 设两侧至首测线距离为 d、e，分隔共 R 行，`P=R(d+e+2)`，高度测线、原横线和格数之和为 S。
  核计划预付 `8192+32P+256S` 次，暂存 `C+32P` 字节，`C=8192+64R+256S`。
  四边前缀共 F 像素，后续读区共 A 像素、单边最多 M 像素、最大深度 D，原图两边长之和 L，
  格数 N，流块上限 B。预付 `16384+12F+64A+256(L+S)+32RD` 次，保留
  `K=32768+F+A+4096N+256S` 字节，峰值 `C+K+65536+64B+32M+256L` 字节。
  每成员 V 版共 U 处绑定、T 个直线顶点，上下边测线、扫描切口、登记、求解及范围数之和 J，
  预付 `8192+128J+512NV+64T+128U(1+V)` 次，原窗口费用另计两遍加 8192 次，暂存按两倍加
  16384 字节。共同尺寸每成员加 `4096+128(J−范围数)` 次，每组加 `4N²` 次。所有核对仍受
  完整历史和整源工作量上限约束。

**贯穿墙旁的斜边复核**（报告 schema 420）。实测一道分隔在扫描内终止、原图两组画面序列
及独立高度均成立时，`native_wall_continuation.py` 只复核其他完整分隔。首末测线之间须有
逐像素连续的片基列，严格位于唯一有向直接边对的完整位置区间之间。两边原角色、同一查询、
原测线及极性必须相符。只复核已有两区支持、对边三区支持的那一侧。每条原测线与原联合直线域
相容的同向原峰必须唯一，已有峰身份不变。缺失处以宽核内最大奇数宽度读互不重叠的原色条，
从全条都属于该墙的片基列起，逐通道取中位数，按原双核及暗侧全程复核全部切口。逐像素
比对与原墙重叠的原色，保留未成功的读数及不连续切口。

将原峰区间和缺失处实测切口包络同时与原联合直线域相交。取结果顶点的算术平均作为见证线，
它在每条缺失测线上必须落在至少两个相邻有效切口组成的连续段内。此线只核实原边身份，
不更换原线，不修改原支持区数、坐标、保护范围或另一侧权限。沿用原两区片基接面资格，
只接受同一照片序号、同一观察和原对边。终止分隔的共享区仍归两张共同保护。

墙数 M，墙像素数 A，测线数 T，S 为 1 加原峰数、各墙列数及带数乘 (1+T)。
规划预付 `8192+64S(1+M)+8A` 次、`16384+256S` 字节。每次复核缺失条数 K、读取长度 L、
像素数 P，另计 `8192+512P` 次与 T 条单区间直线传播上界，保留 `8192+16P+512T+128KL` 字节，
另付 `256P+1024T` 临时字节。报告逐条重放，黄金从原图重读。超限或原峰竞争不授予资格。

**贯穿分隔的局部归属**（报告 schema 409）。出现一道未贯穿分隔时，其他贯穿分隔附近的未归属
画面格仍完整并入两张的长轴保护和所有测线外包。另按原连通分区记录每条实测线上的可达范围，
只用于反证归属。未贯穿处的两张不用。对其余每道有共同保护格的墙，逐一检查这道墙两侧全部
未归属格。测线两侧半个局部核内只要接触任一格，沿用完整外包。其余测线只取本墙这一侧的
原分区界，另一侧保持原保护，不能据此收窄输出、认定间距或赋予一条边坐标资格。

新反证只检查无合并、无连接约束且全部原峰齐备的直接边。逐版核对同一原锚点和联合直线域，
保留原峰、位置、最大倾角和各版完整模型在测线像素两端的投影。与原分区再加半核后仍严格
分离才反证。局部补边只拒绝该次拟补直线。普通报告逐项重建反证，完整黄金重读原分区和共享格。
令 C 为共享格数、T 为原分区测线记录数，有共享格时另付 `8192+128(1+C)(1+T)` 次，
保留 `4096+512T` 字节，临时峰值按其两倍加 `512C` 字节计。涉及局部界的历史角色检查
按每条原测线 `24(2+版本数)` 次计，沿用本次原图读数和既有工作上限。

**片间分隔旁的连续画面**（报告 schema 392）。上述序列中，两侧都有真实贯穿分隔的内格可从
已有画面格沿同一条原测线向分隔补读。排除两组画面序列已用的父、两端和未贯穿处的两格。
原格须恰有一条登记测线。新格与原格等大、横向范围相同，在分隔原读区内侧留一个局部核。
两格不相交，之间最多再隔一个局部核。每侧仅安排距离最近的一处，同距按原登记顺序。
新读区包括两格间全部位置，与该批已读格或补读区有交集则不用。两格均须有独立的二维纹理，
之间及新格所有像素须逐点排除片基和扫描背景。整段的原格中心线及登记测线均通过双核滑窗。
保留原格父身份及成功和失败的补读原色，同源不重复计票。

补读只反证在全历史持续绑定的直接锚点。逐峰核对测线，补读测线须在该边原峰中。原始成员仅
绑定这一条边、所有版本都无邻接且其余边仅作局部细化时，其他照片的局部边不向本格转移位置，
仍计入最大倾角。完整保留被查边原峰、物理域、位移、所有阶段的模型和最大 W。逐格检查整块
画面与双侧半核保护。该反证不提供正向坐标、格序、尺寸或准入权限。

令 U 为本批原格数加照片数 N，T 为测线数。规划预付 `8192+128U(1+T+N)` 次和
`16384+1024U` 字节。补读 K 处，连同原格共 A 像素、长轴长度之和 D、最大面积 B，色域面数 F，
局部核 L。实测预付 `8192+8192K+(1024+64F)A+(512+192F+64L)D` 次，
保留 `8192+4096K+12A+512N` 字节，暂存另加 `4096F+(1024+32F+64L)B` 字节。
历史预检另计每张每变体 256 次及相关原峰每个 64 次。对同一角色的多个纹理格复用完整角度外包，
按原锚点、原峰和顶点合计单位的 256 倍加每个候选格 128 次预付，仍在原完整竞争上限内。

**未贯穿分隔的两侧方向**（报告 schema 393）。在未贯穿分隔和两组完整画面序列均成立后，
核对已登记的直接边对。两条直接边不得参与其他配对、共用原峰或来自合并组。逐峰检查物理直线
联合域的投影落在原峰范围内，包括未配对的峰。直接带至少两区、跨高度带三区支持片基，均无
材料不均反证。跨高度带可有其他配对，只用来否决，不授予边界角色。

按两带配对测线的并集读取原色，同线只读一次。令 g 为过渡间隔，短轴取测线两侧各 g 像素，
长轴越过两侧原峰范围后各留 g 及一个宽核。各读区不得相交或越过相邻实测分隔核心。
严格内部的原色须与首次读取逐字节一致。每条测线的所有内部窗只能接触同一片四连通片基，
内部中位色须在片基色域内。该连通片须有贯穿读区短轴的直列，每行至少 2g 个片基像素，
两侧边缘均落在相应原峰外扩 g 内。越过原峰和 g 后，两侧逐行的局部核及宽核中位色每通道
须比内部高一个原生色阶以上，均值低于对应扫描外缘限值并排除外缘颜色及色差联合范围。
两带各自三区都须有上述两侧双核中位色全部与片基色域相隔超过一个原生色阶的测线。
不跨测线补齐空隙。保存成功或失败的原读区，重放时复用同一批扫描外缘测量。

仅反证正向同格数、所有历史版本始终原样使用同一直接边作为相反一侧定位锚点的排列。
本缝须未实测，允许零调整的名义邻接和别处不复用这两面身份的实测正间隙。接触、重叠、
未知关系仍保留。逐版核对原边身份、方向、联合域、零位移且无连接约束。局部补边遇到
同一反向身份时只拒绝该次补边。不得据此移动边界、缩小双方共同保护或赋予输出资格。

令 T 为测线数，U 为 T、带数、带内峰数、全部边数、边内峰数与直线域顶点数之和。规划预付
`8192+256U(1+T)` 次与 `16384+1024U` 字节。K 个读区共 A 像素、最大面积 B、色域面数 F，
实测预付 `8192+(1024+64F)A` 次，保留 `8192+512K+12A` 字节，暂存另加 `(512+32F)B` 字节。
两条直接边共 V 个顶点、P 个峰，历史复核预付 `(512+16V)×变体数+128P` 次及每条邻接 32 次，每项反证保留
2048 字节。超限时保留未核实的竞争。

**未贯穿分隔的内格和扫描端复核**（报告 schema 400）。上述直接边对、两组完整独立画面
及其余贯穿分隔同时成立后，`native_wall_scene.py` 对内格连续补读最外 g 行单独检查二维纹理、
扫描外缘色域及逐行双尺度片基距离。原格、整段补读和末端共用原父。只用完全包含于原分区、
该侧有同一条测线原峰的读数。未归属格涉及的照片、接触实测墙的两侧、消失分隔的两侧都不用。
按所有原峰、各版模型和全部直线域投影加半核，仍侵入纹理时才反证持续绑定的直接锚点。
局部补边只检查所提直线，不溯及原峰的其他用法。补读末端共 A 像素，另计
`(1024+96F+64L)A` 次，沿用补读临时空间。历史检查按原画面反证计费。

`native_tapered_terminal.py` 从扫描两端分别向内检查。最小 W 内只允许一条具备全部原测线、
向内变暗、未合并且无连接约束的直接边。原峰同查询、同方向、不共用，联合直线域在每个原峰内。
从真实源边到每列首次离开已测亮背景的颜色及通道差范围，外侧双核均值须满足原扫描背景下限，
相邻列离开位置相差不超过 g。至多再经 L 像素须接到唯一贯穿首末测线的四连通片基，
每列至少 2g 个原像素。原峰范围须包含外缘至接点，峰心落在其间，测线两侧 g 内不能先接触
其他片基。离散斑点不能连接断面。每条测线在该分量内缘再向内 g 后的局部核及宽核中位色
须离开片基色域一个原生色阶以上，至少两通道及总和均上升超过一个色阶，均值与中位数均低于
原背景下限。两套画面序列的端格须整格在该分量内侧、与分量相隔至少 g，原测线逐字节一致。

在短轴中心两侧各 g 的全部列，取唯一至少 2g 行实心片基段。仅当原端部直接边连同全部版本
原保护、直线域、方向和模型投影再加半核，仍严格位于该段内缘以外，才能反证其作为照片起边
或结束边的固定角色。局部补边独立复核所提直线。不能据此认定片基内缘就是照片边，也不转授
宽度、Grid、上下边界或输出资格。保留成功与失败读区，按原色和历史各版重放。

T 条测线，U 为测线、边、边内峰和顶点总数。规划预付 `8192+128U(1+T)` 次，暂存
`32768+512U` 字节。每端读取 C 列、A 像素，片基走廊 M 像素，局部核 L、宽核 B、片基色域 F 面，
预付 `8192+128A+160M+256B(C+(2g+1)T)+128FT` 次，保留 `8192+12A` 字节，
另计规划暂存及 `64A+(256+32F)LC+128BC` 字节。每端历史复核预付 `(256+32V)(2+变体数)` 次，
V 为原边联合域顶点数。沿用原整源上限，超限不使用未完成的测量。
片基走廊复用原始色域的必要面预筛及浮点误差保护，按 J 个筛选面另计
`4096+(16+16J)M`，临时量沿用 `guarded_color_filter_cost` 并计入端部全部存活量。
对余下 Q 个像素付 `16FQ` 复核所有色域面。遇数值边界，按原始行块、整幅列宽加付每像素
`16F` 重算，保留原始矩阵形状及首块偏移；超限不提供屏障。

**扫描端片基内侧与照片的接触**（报告 schema 401）。只复用上述两端已确认分量、原测线和原色。
沿扫描外侧向内计深度，取每列该片基的内缘。先检查所有同向支持边的联合直线域，逐条测线须
与内缘至内侧 L 的范围相交。只允许其中一条的整个直线域在一块已登记画面格两侧均位于
画面外侧 g 内。该格原色全部低于亮背景下限、离片基超过一个原生色阶，二维纹理仍成立。
原峰不与集合外边共用。相关拟合若存在，必须同样登记、跨三区共峰、在该格两侧均深入至少 g，
且至少一条原测线上所有可能整点的外侧局部核内，同一片基均严格不足一半。只区分当前接点，
不删除相关拟合或将同一组像素重复计证。

内侧须有与外侧直接边同一完整父查询的原生双尺度宽峰。核对通道、轴、比例、测线次序、三区、
方向、归属域及各峰对直线域的包含。缺峰不补。逐列以两侧各 g 的实测内缘最大值减 g、
最小值加 L 包住全部联合域顶点，所有内缘向外 g、向内 L 仍在原完整保护内。每条原测线的
直线域与实测峰均须在内缘至内侧 L 之间。从内缘起至向内 L 逐行核对 g 行中位色，须低于
背景下限、离开片基超过一个原生色阶，至少两通道和总和相对外侧片基上升超过一个色阶。
直线域向外取整的每一位置按原局部核与宽核复查，原峰另查宽核。核与中心相隔 g，
外侧同一分量严格过半且中位色在片基内，内侧中位色满足相同的上升和背景条件。
在直线参考测线遍历完整保护向外取整的所有中心，只接受两端均闭合的唯一连续双核响应，
外扩半像素后须在原保护内，包含原代表、拟合区间、参考处直线域和实际内缘。

按上文 U、T、C、B、L、g、F，P 为各父查询及直接峰、宽峰总数。每端预付
`8192+128U(1+T)+32P` 次，保留 `4096+256(T+边数)` 字节，在原端部存活空间上另加
该保留量和 `256(U+C)` 字节。每条相关拟合另计 `32P`，每条受检测线 N 个中心另计
`128+16NL(2g+1)` 次。令 X 为各核累计覆盖像素数、Y 为核数、A 为画面格面积、V 为直线域顶点数，
原色复核预付 `8192+128X+(256+32F)Y+(2048+128F)A+128C(1+V)` 次，另计
`256(B(2g+1)+F)+(1024+32F)A` 字节。缺证或超限不授予接触资格，原始外缘证据独立保留。

**未贯穿分隔的整幅可见范围**（报告 schema 403）。两端片基均已确认，且有上述片间分隔两面、
两组独立画面序列和 N−2 道完整内墙时，按最终实测分区复用 `native_strip_rim.py` 核实 H。
检查所有两侧均有完整墙的内格，保留原格序号。未贯穿分隔两侧的照片均不提供 H。原测线、
补测、三区覆盖、双侧物理线域、跨格一致性和工作上限沿用原合同。没有实测高度不启动四边核查。

以各道内墙外侧 RGB 极值为扫描背景范围，上界外扩一个原生色阶。从 TIFF 四边逐像素核验，
记录每条线上任一通道首次离开背景的位置，向外加 g 保护。首尾取全幅最早离开处。
每行从离开点到向内 B 的每个起点，
须连续 g 像素三通道均低于背景下界一个色阶以上才记为暗段。只接受唯一四连通的起点集合，
原坐标相邻、厚度有保证。每个起点只恢复该段原有的 g 个暗像素。首尾覆盖原首末测线间的每行，
端部实心片基框内每行与该分量至少共用 g 个像素。上下覆盖首末实测离开处各内收 2B 间的
每列，且每道完整内墙的每列在已登记外缘范围内须有一个局部核，严格过半像素同时属于暗段
和该墙的原始片基。任一断点、第二条贯通分量或未接回原测量均不供证。未贯穿分隔的完整共享
范围和两侧所有内墙位置原样保留。普通报告从四侧掩码重放，黄金验证从原 TIFF 独立复测。

每格长轴实测范围为 [a,b]，由格式物理上限和最大可接纳保护跨度比例得到最大窗宽 M。容纳这段的任何
固定框必在 [b−M,a+M] 内。与 [a,b] 取外包，保留包括半像素相切的所有原列，记录为半开整数范围。
未贯穿分隔两侧再取双方列范围的外包，两格用同一读区。各格上下分别取该读区里最早离开的
位置，含孤立单像素。整条的连续性和接点仍按全幅核验。每格须容得下独立实测 H 的整个区间。
历史实边仍按全短轴投影。正式共同窗不得超过 M，源内各顶点须在对应读区内，原保护多边形
和源外义务不按读区截短。超宽的实测范围保留完整，交原余量检查。

首尾以内侧实心片基框的外边深度为准，读取前后各 2B；上下按所有内墙最浅前缀减 B 至最深加
2B。四侧均从原图真边检查全部前缀。前缀 P 像素、其后各侧面积 Aᵢ、合计 A、源边长之和 D，
各墙各侧总核查像素 U 为每侧的行数乘以外缘深度跨度加 L 后求和。预付
`16384+12P+64A+256D+64U+N(512+4×长轴像素数)` 次，保留 `32768+P+A+4096N` 字节，另计
`65536+64×最大流式块像素数+32×max(Aᵢ)+256D` 字节。

完整竞争仅在各自 W 已由直接约束协调或独立完整格取得、实边角色及格间关系均已核实、局部细化
闭合且首选与次选为不等价的直接上下边对时，允许用整幅可见范围覆盖未列完的上下位置。保留搜索超限
和两套原投影，各自原尺寸下的余量及源域均须通过。成员上下边尚未测定 H 时，按同一份内格实测
H 与本成员的原高度域求交。W、扫描比例、实边、倾角、原始多边形和逐边保护均保持原值。
两套原投影均按实测 H 重算固定窗、源域和余量，任一失败均不取得资格。保留校准前的主投影和
另一套全部必要顶点，重放时按原上下边各自复算。同一测量在共同尺寸核验中只计一次，仍须取得
全部存活成员共享的独立测宽边对。实边不得使用扫描外缘，历次绑定的代表位置须在本格内，保留历史各版已绑定
模型区间（下述可精确还原的搜索副本除外）、原直线和完整位置在全短轴的投影、连接原始读数及半局部核。
退出的旧边仍须保护。
无绑定的预测保留在历史中，不替代原图位置。合并全部实测分区、两套原始保护多边形和历史范围，
逐格重算固定窗口和余量。两组画面序列、附加画面及每个未归属格的全部可能归属均须受保护。
成员工作量沿用逐版模型、实边、顶点、连接和作用域的整幅核验上界。原窗口核算费用为 V 次、
临时空间为 B 字节时，含两次实测高度复核预留 8192+3V 次与 16384+2B 字节。最终按条带共同窗口原合同
另计两组序列、附加原格和墙边补读。不能从单格、搜索超限或共同尺寸通过推定整条自动批准。

**已贯穿分隔两侧的重复保护**（报告 schema 430）。在上述条带和收口场中，原始分区、
接触格、实测线外包、Grid、整幅读区及未贯穿分隔的双侧保护保持原值。只在另有完整片基墙时，
可核实两侧内容格的重复外扩。按原序号逐一核对实测格、原始连通分区和保留分区。两侧各须有
只触及本侧开口的完整格，全在原片基测量列内。各自整格不能越过本侧开口的长轴极值。
原重叠两端须恰好来自对侧格外沿。设两开口相向极值为 a、b，原局部核长 L、间隙核长 g，
须有 b−a≥2g+1。两组格之间各退 g 后须余至少 L 列且与 [a,b] 重叠至少 g。在该带内复用
原片基及两端已核实的扫描接点，要求唯一四连通分量横贯全幅。对该分量沿长轴取连续 g 像素
的最小值，外部按零处理，结果仍须唯一贯穿。不补洞，不以亮度、空白或无纹理作证。

报告记录分隔序号、核长、复核带及 [a,b]。仅在生成输出保护时，前格保到 b，后格从 a 开始，
两张都保留全部 [a,b]。接触格仍无投票权，各自始终受本侧保护。原始成员、投影、历史范围、
独立资格、余量、最终扫描读区和逐格见证检查继续生效。核对失败或无剩余额度时保留双侧完整外扩。
设 C 为照片数、测量格数、原始和保留未归属格数、原见证数之和，D 为实测墙数。预付
`8192+256C` 次，保留 `K=4096+512D` 字节，峰值 `K+32768+1024C` 字节。
各复核带面积 Aᵢ 另付 `8192+64ΣAᵢ` 次，临时 `65536+1024C+48max(Aᵢ)` 字节。
有分界时，逐成员另计 `128×(照片数+分界数)` 次，最终格号检查另计 `8192+256C` 次。

**未贯穿分隔在可见高度内的保护**（报告 schema 432）。四边扫描与分区已经独立成立后，
保留原全幅共享范围、原分区、照片归属和格点约束。相邻两张有相同的实测短轴保护范围时，
先用原峰和全部直线重建全幅共享区间，再在该短轴范围内重算双侧保护。每个测点须连同整个像素
落在范围内。逐段保留所有倾角、未配对峰和原测线之间的变化，另将最后一对仍见片基的读数按
最大倾角延伸到可见范围外沿。保留分隔终止前四连通分量的完整长轴范围。没有连通证明时，
未归属内容格仍整格计给两侧。

只复核超出上述共同保护的内容格。按原索引核对两份清单及原格外沿。对实际片基分量覆盖了
整格短轴的内容格，分别取靠前、靠后两组的完整短轴外包，按上述全部约束重新投影。只有整格
与对应投影及整个片基分量都严格相隔超过一个过渡核时，才可只在本侧保护该格。相切、跨出分量或
仍有疑问的内容格给两侧完整保留。该检查不增加画面见证，不补分隔，不确认间距符号。
报告 `visible_seam` 保存分隔序号、可见投影和含未决格的共同区间。每个存活成员还须把自己的
原邻接需求并入两格。所有原始测量、四角及最终逐格检查继续生效。任何实测格仍未受保护则拒绝输出。

同一四边核验中，已接续的密集原边仍保留原线和接续后整族直线在全扫描上的投影、全部原始峰、
定位误差和保护区间。仅当密集测线连同像素外沿全部位于独立核实的可见高度内时，附加的半局部核
按可见高度上全部可能直线计算，仍包住每个原始读数及定位误差两端的半核。

C 沿用上项，T 为配对测线数与直线投影位置数之和。测量及最终复核各计
`8192+256C+1024T` 次，最多重投影四个完整区间。测量峰值 `32768+1024C+512T` 字节，
其中保留 4096 字节。成员分界数计入该段，接续后直线族 V 个顶点按 `128(1+V)` 次核验。
测量余额不足时保留原分区保护，复核超限不批准。

**局部实边与搜索范围**（报告 schema 404）。仅上述未贯穿分隔路径，逐角色核对原来没有绑定的
格点与后来直接定位的实边。实边必须是独立的原生变量，两次直接角色核验均确认该坐标，且有
同一角色的实测间距关系。全局或名义锚点、推导侧、其他历史绑定和跨角色复用均不得采用。
联合关联与本成员 W 必须已获支持，格点传播及 W 写入前后须保留相同的原生绑定与间距证据。
不接受另有限制的终端或片间格点。按原相位、步距、宽度和局部修正分别重建原搜索区间与
传播后的搜索区间。每版宽窄两套记录都必须精确等于相应预测、实边区间与代表点的外包，
最终写入 W 后只能剩下实边与该版代表点的外包。正式放置也必须直接使用同一实边的原位置与全域。
满足全部条件时，两份旧搜索副本只留作诊断；每版代表点、原峰、倾角、接点及实测半核均保留。
任何额外范围均沿用完整历史保护。两套原投影、共享分区和联合模型不变，独立余量与共同窗照常核验。
记录原角色、观测身份与两次预测，逐项重放。R 个角色、K 个历史版本、V 个原线域顶点，
额外预留 8192+512RK+64V 次。

**旧预测位于实测片基内**（报告 schema 406）。在同一次四边核验中，复用各道完整分隔的原片基
和两端已验证的光学接点。原生片基测量段须覆盖全部原测线。逐列检查整个短轴，任一像素未通过
就不把该列记作贯通。未贯穿的分隔不生成此证明。分隔合计 A 列、短轴 D 像素，预付
(D+64)A 次并保留 8A 字节。回放从原图分隔及接点重建逐列结果。

只核验上文两侧均取得局部实边证明的同一条正间距。两边必须共用扫描中线、没有连接位移，
测量身份与原关系相符。格点传播前的旧预测加半核 g 必须严格位于两格实测范围及两边全位置
之间。含半像素相切的整个旧预测核须落在该道分隔读区内，中心所触各列都须贯通。
仅对这份旧预测朝外的附加保护，从外向内逐列核实，遇到任何未贯通列就保留其整列及以内
的全部范围，至少保留中心所触的完整像素。两边实测全域及半核、倾角、传播后格点及其半核、
两套原投影、共享范围和固定窗口均不变。每成员另付 32R(g+16) 次，每条局部证明共保留 768 字节。

**首道未贯穿分隔与下一道完整分隔的联合过片**（报告 schema 407）。
`native_paired_advance.py` 的片头路径只消费上述已核实的四边扫描、两条独立画面链、片头接面和分隔。
第二道分隔必须是原片基的供样位置。其每个原始供样窗必须落在第一道完整内墙中，逐像素属于
原片基，且在对应测线的两面之间。只接受一份直接边对和一份跨高边对，直接边对覆盖全部原测线。
两处分隔各自的原峰均需有正间隙、方向、三区、独立归属和共同物理线域。四份边对来自同一父查询，
共用参考测线。聚合测量只核对和扩大不确定范围，不能投第二票。

每条测线上先由原峰的完整位置区间计算有符号间距，同处有多次读数时取外包。两处分隔的共同
测线必须覆盖三区，并在参考测线两侧均有读数。仅当每条共同测线的第二道间距下限都大于
第一道上限，才在同一条测线上相减后取差值外包 D。参考处两对联合直线的全部间距与差值也必须在
这些范围内。仅约束该参考处格点，不由此推算片基贯穿、给边授予定位资格或删除历史绑定。

只在原登记邻接事实触发的单次重拟合内使用。正向片头实边与第三格起边均须为原相位锚，独立秩
为三。第一格末边和第二格两边须均无获权绑定，原聚合末边只有在既有权限检查独立撤出后才可
保留为历史保护。前两道仍无直接绑定关系，其余各道均为已登记实测正间距。格点求解与实际
投影复用前两个局部修正列，第一列为 −D/2，第二列与它相加严格为零。第一格末边至第三格
起边均须服从原直接边的完整位置区间，两处间距、同一 W、同一步距、尺度与所有原锚点同时成立。
这两列对后面各格的累计影响为零。局部实边只有在已取得独立坐标权限并属于实测间距时，才能
与相位锚共同确定最大位置残差最小的代表点，不参与定秩或增加硬坐标约束。消费来源 W 时同一
代表点和联合域须保留。所有曾经绑定的原边、未贯穿分隔的共享范围和两套原始投影继续保护。

第一道实际间距已有原图同线全域，保留整个实测外包。用该关系原有的两次极值求解投影同一联合
系统的片头锚点。投影为凸区间，必须覆盖片头原色复测响应两端及其间全部位置。格点和原生代表
间距均须在实测外包内。缺少接面、跨度不足或任何角色无权时仍不通过。未取得双间距证明时沿用
完整的独立片头偏差传播。共同尺寸复算时逐成员把原实测 H 与该成员原 H 状态求交，核对实际
放置的两轴范围；不把写入前的 Cross 高度当成已写入的独立实测状态。

整幅历史保护遇到已完整验证的密集连接时，保留原父边在全短轴上的全部倾斜投影，同时给所有
仍满足每条连续测线的联合直线在全短轴上的投影、原完整位置、密集位置保护、原始区间和全部
定位尾部加半核 g。无连接时原保护不变。所有新旧义务均在选窗前确定，不以剩余预算选线或缩框。

沿用原片基及全集工作池。令 T 为测线数，U 为 1 加 T、边数、带数、边与带的全部原峰引用数
及供样窗总像素。预付 `8192+256U(1+T)` 次、`16384+1024U` 临时字节与 `4096+128T` 保留字节，
直线域求交另按原方法预付。R 个角色每次登记重拟合另付 `1024+128R+8R(R+8)` 次，沿用同一次
求解和原内存上限。历版连接另付每条密集测线 16 次及每个已验证联合域顶点 64 次。报告逐成员
复核供样、原锚点、间距、费用、H、每条原线与共同窗，黄金从原 TIFF 独立复测。

**相近暗带分区的整幅可见范围**（报告 schema 390）。仅限上述两条独立画面序列已证、正向单通道
覆盖完整原图、照片顺序及邻接已确认的任务。原生直接格点约束须独立闭合 W，首格起边用该 W
推导，首末格结束边都须有跨源直接边资格。H 保持原扫描比例与格式范围，不能使用候选上下边
修正。全局 Cross 仅缺成对支持时，须完成全部登记、成员投影和局部核查。逐格直接格点域必须与
本次胜出的排列相同，所有成员登记完整；允许的未决原因仅为没有物理组、缺成对支持或配对不等价，
不得有比例反证或工作量超限。保留全部原结果。该证明只核验可见范围，不能给任何配对补资格。

用所有暗带的原始光学接点检查同一对扫描外缘，包含未用作分隔的暗带。两侧都须在每个连续测量格
接通，首尾逐列核对整列颜色范围，未证实为背景的末端列不能越出末边保护。另从原图两侧向内
逐列核验全部原像素。每侧去除的背景深度取全片最短连续背景、最浅连通接点及各暗带最短前缀
的较小值，再退让一个过渡核。任何未知像素留在保护中。逐格保留整个长轴连通分区和两条实测
画面链。首格可能与更早的残格处在同一区，故用首格实测末边完整下界减 `max(格式 W 上界,
实测 W 上界)/cos(4°)`，末格用实测末边完整上界。两处按参考线到最远短轴像素外沿的距离乘
`tan(4°)` 向外投影，与原格点端界取外包。所有长轴范围再外扩过渡核。原始保护四角全部参与合并，
原窗口、重建后的固定窗口均须通过各自余量，源外原保护或缺少直接权限不能走此路径。

内容检查仍查询实际裁切多边形。只在上述证明成立、用户指定少于片夹满格的张数时，复核首格起侧
每条跨线记录。按各自横向单元两端外沿投影首格最早可能起点，使用原物理末边与绑定全区间的外包、
最大 W、最大倾斜和一个过渡核。裁切线最内位置加完整向内内容支持深度及半像素，仍须严格早于
该起点，且差大于 `1e-7 px`。所有行均满足才确认穿过的局部内容属于首张之前。相同内容身份的
不同行逐行复核，任一行不成立则保留原否决。上下边、末边及格间内容检查不变。开发报告保留末边
身份、全部跨线身份、行数和最小净距。普通及开发验证都从原登记内容和实际张数复核，黄金另复测
原 TIFF。不得借内容修改格数、定位或留边。

沿用逐格测量后的剩余原图额度。对 N 张、C 个占据格，预付 `8192+4096N+128N²+128C` 次，
保留 `B=8192+4096N+16C` 字节，规划峰值 `2B+256C`。双轨与终端沿用原光学分区上界。
长轴 L 列、两侧原像素读区合计 P 个像素，预付 `16384+16P+64L` 次，保留 `16384+P+64L` 字节，
峰值另含原扫描外缘临时上界和 `64L` 字节。保留完整测量、掩码和计费以供复核。

该分区中的内容格若只触及一道实测分隔、只连到其中一侧照片，且中位色有画面信号，则保留为未归属。
完整内容格同时扩大相邻两格的可能范围及各测线包络，不得充当任一侧的画面见证。没有连到照片、
跨过两张照片或多道分隔的实测画面仍阻断分区。每格仍须另有三区实测画面。完整端部、原位宽高、
短轴保护和自动输出均须另证。报告留存原始分区、未归属原格与分隔编号，黄金重放原 TIFF。
仅在上文“已贯穿分隔两侧的重复保护”全部核实后，输出可分开保护片基两侧的接触格。

沿用原片基全曲线、颜色及材料墙额度。设带数 B、测线数 T、原过渡数 P、M 为 `(1+T)B+P`，
供样安排预付 `8192+256M+32B×bit_length(B)` 次工作和 `16384+512M` 字节。S 个曲线采样位置和
K 个供样候选的局部搜索另付 `8192+64S` 次、`16384+64S+256K` 字节，保留 `256K` 字节。
实测分隔数 D、未归属格数 U、各格测线区间总数 R 时，共同保护另付 `4096+64U(1+D)+128R` 次，
保留 `4096+512(U+D)+128R` 字节，临时峰值按其两倍计。报告 schema 为 310。

**长片头与完整暗带边对**（报告 schema 375）。正向至少三格，原成对供样不止一处，合格暗段
刚好多一段时，`native_paired_strip.py` 核验最前两条相反的全测线直接边。两边原峰间须有至少
最小 W 的完整区域。由首线至末线再各扩横向局部半径，矩形内逐原像素 RGB 必须全零，
已读的完整曲线格也必须全零。第二条边所有原峰都要与第一暗段相交。报告用原坐标矩形无损
表示整块零值，黄金重读原图。全黑本身不能删除一个空白曝光，指定格数与所有暗段仍保留。

其余暗段须逐一对应全部有支持的直接暗边对和跨高暗边对。两种中心都在段内，差不超过一个
过渡间隔，直接中心的相邻距离在过片域内。每条直接边各原峰方向一致、来自原格网上已完成的
同一次测量，原峰不能跨边复用。跨高结果只核对位置。按直接中心前后各一局部核复核原片基
色域，三区都有命中才安排原图读区。保留所有合格供样内核与两端过渡间隔，各读区互不接触。
合并供样只建立一个色域。每个供样像素都须与所属原读区逐点相同且处在同一四连通分量内。

若一侧光学接点与分隔主体间有一条细亮线，原双尺度连接须已到外侧片基。局部核内只允许一个
不超过过渡间隔的连续断点。亮线两侧至少各一个过渡间隔的原片基，线内每个像素逐通道低于
扫描背景下界一个原码值，同一通道须高于两侧上界一个原码值。至少一个短核的连续行要在
同一通道通过，相邻亮线实测区间相交，另一侧逐行直接接通。仅连接分区屏障，原色、供样与
保护义务保持不变。分隔还须经八连通复核，分成用户指定数量的不同区域。

首末分区仅缺一个外区内容格时，限于从相邻分隔向内的最小 W 扣全短轴最大倾斜及局部半核。
在中区按距外区中心测线的距离和原坐标预选两格，父身份不同、长轴范围不相交。两格各自
通过原图二维纹理复核。从原格至外区中心测线上的同尺寸格，整个矩形逐像素各通道都须高于
所有供样上界两个原码值，至少一个共同通道全程低于所有扫描背景下界两个原码值。保留完整
读带与原父身份，复核目标格原色中位数，不重复计票。延伸格只核验分区，不提供独立纹理、
终端、尺寸或输出资格。内部各格按下述三套色域规则另查原内容，保留接触分隔的两侧保护。

原供样表另保留每窗 256 字节。记原登记及峰数 N、指定格数 C、测线 T、局部核 L、过渡间隔 G、
供样像素 P、原色域面数 F、原曲线编码长度 B、全黑区面积 A。原池另付
`20480+256(N+C²)+4B+64P²+128P(1+F)+32TC(⌊2L/G⌋+4)(F+1)+8A` 次，
保留 `8192+1024C+256CT+512P` 字节，另预留 `81920+512(N+C)+4B+65536P+512FLT` 字节。
接点每墙按待查行的总像素 S 另付 `8192+512S` 次与 `16384+128S` 字节。内容排序按原格数
和位长、原测线数预付。每条延伸读带按面积 R、原格面积 D、合并色域面数 H 另付
`8192+256R+512D+128H` 次，保留 `2048+12R` 字节，另按全部读带面积的 128 倍和每面
4096 字节预留临时空间。内部纹理沿用整格初筛、三色域与剩余像素分段付费，不保留半份结果。

**长片头之后的逐格顺序**（报告 schema 376）。上述带符号的完整分隔可在原测线及相邻半步上
补查各格八等分内两端的原格。复用初筛，端格仍限于最小 W 扣全短轴最大倾斜和局部半核。
共享格向两侧扩充分隔禁区，整格离禁区须超过半核。延伸格及其原父不得参与。保留追加读数
`strip_samples`。中间每张与至少一个端格须有三区原图纹理，另一端至少两区，同一父不得跨格或跨区。
各相邻格须有整格间隔大于 `Wmax/cos(4°)+2(短轴长度×tan(4°)+半核)` 的画面。再将每个原格
按自身最远角点向短轴中线投影，两端各扩最大倾斜和半核，依次选取与前格间距超过
`Wmax/cos(4°)` 且结束最早的原格。移除所选父后再取一条，逐格要求不同测线、矩形不相交。
两套完整父身份记入 `strip_chains`。缺任一条件沿用原内部核验，不补齐缺区。

顺序可用于下文首次投影和原分隔复查的调度。逐格切入画面的反证仍须在三区各有实测内容越过全部原峰与绑定范围，首末外边还须
核验最小宽度和邻接。内部单边反证须为同一独立直接锚点，三区支持、对边未绑定、无相关接触或
重叠。原峰按全倾角投回中线，连同物理域、保护区和所有阶段的模型与绑定合取外包。最有利的
位置加半核仍不足最小 W，且每条原峰测线对本地分隔独立得出同一结论时，才可排除。物理域须
落在各原峰内，每条线上还须有不同父的原图纹理整格位于原峰与对面分隔之间，两侧留半核。
独立核验不提供新尺寸、终端、空白格或输出权限。报告按全部阶段重放。

设 K 为加半步后的测线数，M 为原格数、延伸格数、初筛计划数及 `16CK` 之和。追加计划预付
`8192+256M(1+K+bit_length(M))` 次，保留 `8192+512C` 字节，原临时区另加
`16384+1024M` 字节。整格读数与三色域按原路径单独支付。逐峰宽度复查在原检查外再付
`64(1+确认格数+分区测线数+阶段数×(1+C)+原峰数×(4+物理域顶点数))` 次。

由实测暗带边对供样且每道分隔均接回两侧扫描背景时，`native_paired_partition_texture.py` 可核验
原方案声称的边是否切入同一分区的实际画面。仅用原分区中完全归属的内容格，保留所有未归属格和两边
保护。在原测线和相邻测线中点按分区八等分，分别读取靠两端的内容格。用已接回分隔内部的同一供样，
建立原像素和两个横向尺度的片基色域。格内每个像素都须落在扫描背景范围外并离开全部片基色域。
测线上的原值及两个核的滑动中位数分别核对片基，原值各通道都须低于扫描背景下界。整格还须通过
二维纹理核验，重叠的已有中位色记录须一致。同源读数只用于一份画面证明。

两端另从 TIFF 外侧沿全部原测线及中点复读。深度取间距上界与步距上界减宽度下界的较大值向上取整，
再加宽核和两个过渡核。扫描背景首次离开处的过渡核内须有实测的双尺度有符号接点，整段外侧逐通道
高于内核。保留首次离开处及所有合格接点的包络。两端须各有唯一、不同的三区直接边与原峰完全相容。
从实测扫描端保留过渡量到最近片基分隔的跨度须落在照片宽度下界与步距上界之间。不把扫描端当成照片边。
从相邻分隔向外一个最小照片宽度内的整格可参加核验。其外仅取同测线剩余区域最近、最远两个整格，
跨界格不用。须与同一分区、同一测线上最近的合格内格有不同的原内容身份。两格共同横向范围须包含
测线且至少宽一个完整过渡核，之间整条原像素带逐点离开供样各尺度最大值另加两个原码值的范围和扫描背景。
两端未闭合时，常规读数仅采用双分隔之间的整格。下述三区间隔核验可单独复查端格的画面归属。

仅在完整历史账本中，沿用有向直接边的联合反证。原峰、方向、保护域、模型、全部投影和局部变体必须
对同一原边同一角色一致。只有三个不同空间区、测线和原内容格都严格越过全包络及保护量才排除该解释。
缺纹理不提供反证。附加读数不进入同线无方向判断、未绑定位置、照片尺寸、锚点、分区边界或输出权限。
普通报告按原图顺序重建端部、格子、连接和费用，黄金从原 TIFF 重测。报告 schema 为 318。

**横向取色与三个区域的逐格间隔核验**（报告 schema 352）

没有可用的直接暗带供样且额度充足时，`native_strip_registration.py` 可用聚合峰安排一次原图复读。
同一查询的三个区域都须有负、正两峰，区域、测线序号和坐标逐项覆盖同一套完整原测线。正间距
上界不越原调度范围。三个严格内区的交集须容纳局部核，距两端均至少一个格式最小 W。先在唯一
登记曲线段内核对供样核及下述两侧偏移核均完整、互不重叠，再按对比下界降序、原身份升序只读首项。
读后颜色不符不改试其他读区。聚合测量不充当直接边或片基证据。

在交集中心取一个局部核长的原色。沿全部原测线取样，并从两侧最外测线各向外按横向过渡核步长
取一个宽核内的完整步，首尾不得触及光栅边。在既有逐线 RGB 曲线上向两侧各移
`round((W下界+W上界)/(4×曲线步长))` 格。每区至少同一条原测线的两侧全部对应格逐通道
严格高于全部供样原色和该线供样区中位曲线的最大值另加一个原码值。缺侧、跨界或位置不分离即失败。
沿用原分隔数、同片宽度与四连通检查。每道分隔须实测两侧光学接点。全部供样在唯一一处分隔原读数中
逐点一致，位于同一片基分量中，且在两侧最深接点内留出过渡核。该检查不给扫描端或照片边坐标。

若上述固定偏移核和原有持续片基测量均不成立，且仅有一个供样、无独立终端片基、各条边以扫描
中线为参考，允许复查暗带两侧的原图反差。只接收至少三格、恰有格数减一条合宽窄带的序列。
窄带距源图两端均至少一个最小 W，相邻窄带间不能另有超宽片基。保持原逐线曲线和全部
候选段。仅在相邻原测线正中向下取整处补读曲线，各条局部核不相交。供样两侧均避开最大间隙，
在最小 W 内再向内避开同一间隙。每区至少两条测线含一条原线，在同一测线上左右均有整宽核，
每步三通道中位数都高于全部供样和该线供样段最大值一个原码值以上。只调度原图复读，不新增峰。

保留单一供样、共同宽度及不相交读区检查。每段复读原窄带与居中核的并集。所有供样逐点连接
到同一原片基，所有窄带要有贯穿全部原测线的唯一四连通分量，逐带复核两侧真实光学接点。
原分量未在连续短核行直接接通时，可核对上述细亮线。此时外侧须有另一唯一原片基分量贯穿
整段，且不达外侧原测线。连续短核每行必须从扫描背景按双尺度接入外分量，局部核内一段不超过
过渡间隔的亮线接至内分量。线内无片基，沿用逐点背景上限、两侧完整过渡核原色上界、同通道和
相邻行相交检查，另一侧直接闭合。两端各加一个短核后，所有外接点和亮线外沿仍须在同一四连通
片基内，内沿各列可见原分量。仅在屏障中接通实测亮线与外缘，外分量内部孔洞保留。原色分类、
供样和原始内列界不扩张。仍须通过整组八连通分区和三区内容核验。

接触分隔的内容格由两侧共同保护。仅在首尾分区从邻墙向内的最小 W 扣全短轴最大斜移和局部
半核内，逐格测原有完整内容格的中线。内格复用原八分段纹理测量。共用接触的父身份不参加
两条投影链，所有链上内容格须避开整个墙读区、共用接触和局部半核。每张三区都要有独立内容，
相邻照片另按全幅最大跨度复核。两条链的原父身份完全分离，报告同时记录具体格索引。原内格
独立验证的纹理仍可用于三区反证，不因贴近墙读区而冒充链上内容。两链只可核验持续绑定的
相位锚点，须保留各版本的原峰、方向、位置偏移、最宽 W、整格像素范围及两侧过渡保护。允许按
同源首次投影规则对原始映射独立复算，不获得签名边对、间距、W、H、Cross 或直接输出资格。

报告 schema 379 保存补测中位数、成对亮段和链上内容格位置。原测线 T 条，每线原曲线 R 步，
补测部分每线 D 步，每步 P 像素，供样 C 个，令 M=(T−1)D。原图与回放均另付
`16384+(512+64P)M+128(C+T²+RT)` 次，保留 K=`8192+24M+512T` 字节，
峰值 `K+128(M+DP+RT+C)` 字节。单墙 S 个像素的细线连通复测另付 `8192+768S` 次、
`16384+128S` 字节，只核对首个完整短核。沿用原分区、纹理、双链和首次投影计费，
双链规划另按全部原内容格数增加一次规划规模。超限或缺证不授权。

**双链顺序下的原测线接面反证**（报告 schema 380）。上述补测或长片头分区取得两条完整、
父身份分离的画面链后，`native_strip_departure.py` 在正向分区逐墙检查原测线。每道读取区为
原墙两端各加最大可能间距和一个宽核，互不重叠且都在同一原条带内。每线用原局部中位数，
向两侧找到墙外第一个非片基格，保留所有线的最远范围，加一格允许偏差和一个宽核后仅补读
该范围内的宽条带。缺少任何一线的墙内片基时，该墙不提供反证。

两尺度必须在墙里接到同一段连续片基。每线仅允许一段经过完整墙内格，至少容纳局部核。
至少一格在该测线上有原片基，且两种横向范围内的原连通分量都须过半，不能使用补过的扫描端。
逐侧、逐线从该段取两个尺度上第一次离开片基的位置，差至多一格。沿用登记片基的双核跃升、
前后颜色完全分离和邻格跃升检查。近侧一个宽核内重新出现整段局部核片基，或两尺度共同
强通道不足两个时，保留该线原始完整读区且不计支持。其余接面取两位置外包，各加一个局部核
和一格。在宽条带两端同时核验允许线域。每区至少两条原测线通过，至少一条三通道通过。

只在已有原图反证未解决时核对原来持续绑定的直接相位锚点。所有变体须同向同张数、无邻接调整、
零偏移、同一线域。锚点至少跨两个空间区，其每条原峰测线都须通过对应接面的双尺度三通道检查。
保留各阶段模型、原绑定、原始保护区间与各峰实测位置。两份直线域在参考线及最外两条原峰测线
像素外沿投影，仿射极值已包含中间每一点。各原峰本身和各测线的接面位置仍逐条并入。只有整组
原位置均向照片内侧越过接面外包及两个局部半核，才可排除。原解释及其资格缺口保留。该读数
不授予坐标、格间关系、尺寸或输出权限，不能借其他分区的保护证明完成出片。

T 条原测线、M 道墙、P 个片基色域面，原中位数十六进制长度 J，所有原读区合计 B 个局部格。
预检计 `16384+256(T+M)+4J+B(256+48P)` 次，峰值取 `16384+1024(T+M)` 和
`32768+16J+128B(P+8)` 的较大值。计划内两个尺度共 D 格，补读 S 像素，单线最大 A 像素。
实测另计 `32768+64S+D(512+48P)+8192MT²` 次，留存 `32768+24D+16384TM` 字节，
另留 `65536+16J+128A+128D(P+8)+512T²` 字节。F 格、V 个变体时，成员预检
`64(F+V+1)` 次，各绑定接面再计 `32+8×接面顶点数`。首个模型已无法反证时跳过，余 C 面
另计 `64(T+C+V)` 次。此处和双面测宽的接面逐边复核均按两线顶点总数 K 与原峰数 N 计
`32[16+V(8+K)+4T+3K+12N]` 次。沿用原接面临时区与反证保留量。普通报告重放读区、
接面和全部绑定，黄金验证另从原 TIFF 核对。

原边对供样的序号分区若已测到双侧外缘，原连接未成段，可在同一原图读区核实外缘内的全黑窄带。
只在一侧查验，另一侧必须逐行按原规则闭合。连续至少一个过渡核的行须量到完全相同的起止列。
每行在外域与原片基分量间只有一个三通道全零段，长度至少一个过渡核，起点是本行有符号外缘切点。
黑段两侧紧邻像素须在同一通道高于一个原码值，内端至片基前的每个像素各通道均低于外域下界
超过一个原码值。外域至片基总长度仍不得超过局部核。用本行最外切点和黑段实测内端各外扩
两个过渡核限定连接，逐个中间像素核对原双尺度有向响应。仅连接分区，保留原片基列、外缘范围、
原始颜色及接点权限。复测 R 行、每行 C 个像素前，在原源池按 `stock_optical_bridge_recheck`
另付 `4096 + 512RC` 次访问与 `16384 + 128RC` 字节临时量。缺额或原读数不能重放不得据此闭合。

双面取色的光学分区若已读取片头片尾而至少一端无法登记，须无跨分隔内容和待定归属，各区均能
容纳最小 W，才可复查端格。令 `d=短轴长度×tan(4°)+半局部核`。仅在首尾两道分隔各向片端
一个 `W下界−d` 的范围内，沿原测线八等分取两端整格。沿用内格的逐像素色域、纹理与同线多尺度
分离核验。保留原分区和扫描端缺证状态。

`native_guarded_scene_rays.py` 在每个区域分别从两端检查完整序列。相邻见证整格的最近距离须
严格大于 `W上界+2d+1e-7 px`，正向取可行格中结束最早者，反向取起点最晚者。每次都须覆盖
用户指定的全部照片。不同区域或照片不能复用原内容身份。两次遍历只算一份证据。报告
`regional_chains` 按区保存两次遍历对应的准确读数下标，同一原内容的其他格不可替换。
仅将反向首格、正向末格的见证加入已绑定边反证。三个区域均须严格越过同一边所有变体的保护包络。
片端朝外的绑定还须在全部变体中均无邻接关系，且将原边包络投影到整个短轴后，到相邻实测分隔的
最大跨度加保护和 `1e-7 px` 仍小于格式最小 W。缺证不删解。不给端点、尺寸、未绑定位置或输出授权。

**扫描外缘有偏色过渡时的画面反证**（报告 schema 371）。双面供样、各墙双侧光学接触及上述
无共享、无未归属的整格分区成立，至少一端未登记，原内外格均未确认任何纹理，且全部原边共用
短轴中线时，`native_paired_exterior.py` 可复核已付费的同一批整格。每侧取实测前缀内每个像素
都符合该侧原色范围的全部原列，三色极值须逐项复现原登记值。该集合包含原接面测量的全部列。
从头至尾保留过渡像素，不改变外域、原色下界或扫描端登记。

用全部前缀像素建立 R、G、B 和 R−B、G−R、B−G 的联合限制。原通道各外扩一个原码值，差值各
外扩两个。画面格每个像素均须至少在一项严格分离。全部外域列的每个完整局部核、宽核分别取
三色均值，再按通道取各自下界。画面格中位色须低于局部核下界，每个像素须低于宽核下界，
三色均留一个原码值。原有二维纹理、逐像素片基上界与三套色域、同线双尺度分离仍须全部成立。
各项是对同一批原像素的联合检验。

复用下文不足整格时的中线投影、三区独立身份及逐对整幅跨度检验，按用户格数形成完整
`projected_chain`。仅供已绑定原边的三区画面矛盾和两墙间的单边最小宽度反证。朝外端边仍须
通过上述无邻接与最小宽度检查。该链不给逐区双向序列、片端登记、尺寸、片夹准入或输出权限。
回放从原墙与原画面格重建全部限制和序列。沿用原工作池，按上述外缘复核预付 `8192+E` 次，
按最大单墙预留临时空间。再按格数、格面积及色域面数分段预付筛查和所有通过初筛格的完整
色域计算，费用不足时不使用部分结果。

**端格外边到分隔前画面的最大跨度**（报告 schema 405）。上述 `projected_chain` 完整时，
可另查端格外边是否离最近的内部分隔过远。所有历史版本须格数和方向一致、无邻接关系、
始终以同一条全测线直接边为唯一对应的相位锚点。要求双面供样、没有未归属格，分隔左右原测线
相同且两侧全部范围严格分离。沿用分隔两面的近侧读区，最大距离为各版最小 W 的最小值减
全短轴最大可测倾角位移及半核。整块已证纹理须在实测线跨度内，离分隔最宽范围大于半核，
且到最远对应面的距离小于最大读距。每侧按原测线三区各取最靠近分隔的一块，六个原始父项
必须互异。选取不依赖候选位置，不增加纹理投票。

复用 `divider_span_conflict`，先外包原峰、完整位置、直线域、各版绑定和模型，计入各版最大 W，
再并入对面历次位置和退出的实边。两端分别按完整测线跨度支付最大倾角位移，另留半核与
`1e-7 px`。仍够不到本格靠近分隔的全部三区画面才反证该成员。不得据此认定片头为空、推算
边界、补短轴资格或批准出片。原历史 K 版先预付 64+16K 次，每个需核实的端部按全部已证格 C
及分隔两侧原测线记录总数 T 另付 512+48(C+T) 次，再按原最大跨度规则逐项计费。
每份反证保留 4096 字节，回放核对分隔双方原格、全历史及原始测量。

**扫描端首次离开后的同线续读**（报告 schema 410）。已有完整 `projected_chain` 且仅一端登记时，
`native_projected_ends.py` 保留两端原读和原序列。缺失端的所有原测线和半步测线须已见扫描背景
结束，外侧均够宽核与过渡保护。只为内侧核缺像素的情况续读，深度取全部首次离开深度的最大值
加宽核和两倍过渡保护，严格小于最小 W 和源长一半。原读加原方向的新后缀一起核对全部明暗接点和
原峰，仍要求唯一对应。两端须是不同的全测线实边。扫描背景的边只用于安排画面复测，不是照片边。

无未归属或共享格时，首末分区各安排一处原内容格。整格避开扫描端接点和半核，向短轴中线按
最大倾角投影再加半核，仍在相邻分隔一侧最大 W 范围内。首格选投影末端最早者，末格选投影
起端最晚者，同值沿用原顺序。排除原批次用过的父项，复核既有中位色。两处都须通过整格二维纹理、
逐像素片基、扫描外缘色差及中心列双尺度复核。中间各格沿用已证画面。两组序列逐一复验每段的
最大 W、最大倾角、整格和半核，全部父项互异，同格测线不同，像素不交。保留首读未登记状态，
不得由续读推断引片为空、端格完整或有尺寸权限。

先复核已有证据。仍存活的解释若所有版本持续绑定同一定位锚点，才按两组画面检查。原峰和模型
在原最大倾角下的外包若已能碰到画面，跳过不可能反证的全组重算，每次付
`64(1+原峰数+版本数)` 次。其余沿用完整测量、各版方向与位移、模型、原峰和最宽 W 的逐格
反证及工作上限。同一角色的原峰与模型外包只构造一次，同轮其余画面格逐格投影各付 64 次。
测线数 N，首读深 D、续读后深 P，先付 `4096+64ND` 次核验首读。U 为边数乘 N
加原峰总数，续读付 `8192+256NP+512U` 次，保留 `8192+12N(P−D)+512N` 字节。S 为原内容格、
原批次、确认格、中位色记录及格数之和，K 为格数，两块总面积 A、三套色域总面数 F、半核 G。
规划付 `8192+256S(K+1)` 次；复核付 `16384+(1536+128F+64G)A+256S(K+1)` 次，保留
`8192+12A+2048K` 字节。沿用原临时预留，另加规划空间 `32768+1024S` 及分段像素空间。
报告保留原始后缀、接点和成功或失败的两处读数，重放从首读和原分区重新安排。

**双序列内格的高度下限与短轴保护**（报告 schema 411）。上述同线续读得到两组独立的完整顺序后，
用 `native_strip_rim.py` 在两道完整墙之间安排原测线和互不重叠的补测。内读保留所有测线，
不能用缺两端的短弦拟合完整上下边。沿用第一处片基平台、双尺度原色和局部色域检查，任一
冲突或超限均不提供高度。以下 L、B、g 依次是短轴局部核、宽核和过渡保护。

- 对每个接点，从全部可能位置再向内避开 g，在原宽核中央宽 `2g+1`、深 L 的单个区域核验画面。
  每个像素均须在本处扫描前缀和已登记墙的 RGB 及通道差联合范围之外，并离开片基色域一个色阶。
  同一通道须整块高过原片基上界两个色阶，L、B 两种深度的均值均过此界且高过该测线片基平台
  一个色阶。失败不换位置。两面均成立时，以块内端间距按最大倾角扣除整个横向宽度的不确定量。
- 中线两侧各至少两对，均有原测线，跨度覆盖原范围至少一半。全部单面及成对接点须容许同一组
  上下直线。任何内端下限超过物理上限均停用。用首个合格内格最弱的下限提高 H 下限，保留物理
  上限，其他完整内格必须容许该范围。不提供边界位置，也不计作同一批像素的第二组独立证据。
- 沿片长逐列从上下真边检查全部扫描前缀。每侧读取深度为该侧最大墙前缀加 3B，内侧从最小
  墙前缀减 B 开始。候选暗点须在原背景色域外，且 RGB 和低于该侧各墙背景下界之和的最小值
  三个色阶以上。取首次离开至内进 B 的连续 g 像素起点，须有唯一四连通分量跨过两套序列
  的全部画面格。任一未读完范围的列均不可接续。每道墙只看登记宽度内未经补齐的原片基，
  两侧各自最外 L 行与相连暗段重合均须严格过半，另有共同的连续 g 列逐列、逐侧严格过半。
- 保留两个分量各自全长的最外偏离，向外加 g。所得短轴区间须容纳 H 上限、能放入 H 下限含
  固定留边的高度，且在双方共同连通的列内覆盖所有顺序格。这个局部证明不外推，不能据此
  判断引片为空、补出首尾、删除旧保护或豁免成员资格。报告保留原测线、未通过的读数、内部
  距离和逐列掩码，重放逐项复算，黄金另从原 TIFF 核验。

测线沿用原预算，额外保留原分区临时量。共 n 对线、m 个接点，接点原读合计 S 像素、最大
读区 P、片基面数乘 `L(2g+1)` 为 F。内侧核验付 `16384+192S+128mF+256n(n+8)` 次，
保留 `8192+1024n` 字节，另付 `65536+256(P+F+n)` 字节。沿片长 N，墙数 K、墙总列数 C，
内读起点前共 R 像素，内读共 A 像素、单侧最大 M，逐列核验付 `16384+12R+96A+512N+128(L+1)C`
次，保留 `32768+R+A+1024K` 字节，另付 `65536+64×流块上限+32M+256(N+C)` 字节。

**双序列内格测宽与端格归属**（报告 schema 412）。在上述共同列内，对正向序列中两侧均有完整
片基墙的每一内格，从墙的复测范围外向画面读。L、B、g 为长轴局部核、宽核、过渡保护，R 为
短轴宽核半径。最深读至间隙上限与「过片上限减 W 下限」较大者向上取整。左右读区须分离，
避开同格全部测高原线、补线的宽核，包括失败的读数。每条原线两侧 R 内须是未补齐的原区，
每列均有片基，宽核、中央 `2g+1` 和原线各自严格过半。墙内原色只作对照。

- 在中央 `2g+1` 找首段连续 L 个像素，同一通道全部超过片基供样上界两个色阶。L、B 两个深度
  的整体均值及至少两个通道均须高于同线片基中位色一个色阶，保留同一正向通道。整块 B 通过
  扫描外缘色域、三套片基色域及原线双尺度检查，且与两组画面像素均不交。失败不得改用后段。
- 每侧用中线两边不同区域原线上的完整像素格，保留 L 向内深度，按所有角点内插至中线，禁止
  外推。两面合计覆盖三区，外界保留整道墙。至少两张不同内格各有一对，全部完整对均须提高
  W 下限且与先验及彼此相容。不完整读数仍登记。测宽不授予首尾位置、接点或自动输出资格。
- 端格紧邻的内格已测宽时，只在端格两组已确认画面的靠墙一侧，从原核验格中取三区各一块
  离墙最近的画面。保留原父项，像素不交。相邻照片从远侧最宽松的边界出发，按最宽 W、
  最大倾角、整块和两份半核保护仍到不了这三块，才可检查端格内侧的持续锚点。登记全部版本
  后按实际最大宽度和斜率重查三区。至少两个区域均能排除同一锚点才记反证。原两组画面优先。

K 为格数，T 为测线数，`n=2(K−2)T`，C 为墙总列数，D 为墙原色编码总长，S 为确认格数、n、
C 与测高线数之和，A 为单条最大面积，F 为三套色域总面数。规划付
`32768+4D+256S(K+1)+128n(T+C(2R+1))` 次，临时空间 `65536+2D+2048S+256A` 字节。
片基合格的 m 条付 `m(128A+B((512+32F)(2g+1)+256+96F+64L))` 次，保留
`16384+m(1024+12A)` 字节，另加 `(1024+512F)B(2g+1)` 字节和规划空间。每个有绑定的待核端
另付 `64(K+3(1+版本数))`，投影与完整登记仍按原上限计费。重放从原墙、测高计划、原始条带
和原内容格复算，保留缺证面。

**片头宽片基与第一张照片的归属**（报告 schema 413）。正向、原始内容格全部唯一分区且每格
有内容时，可以复核原扫描在第一道分隔前已测出的唯一宽片基段。其宽度须超过间隙上限且小于
W 下限，距第一道墙至少 W 下限。保留原用户格数、分隔、顺序和每个原始内容格。仅登记完全
位于该段之前的首格见证点，首格必须另有见证点，其他原见证点及全部已核实的画面均在该段之后。

首套画面原样复验。用原核实格和独立端格组成第二套完整序列，逐格测线不同，两套父项不同、
像素不交，首格还须位于不同区域。两套均按最宽 W、最大倾角、整格和半核检查全部相邻关系。
两套首格各自与每个片头见证点的距离，扣除相对横向距离引起的角度不确定性和两份半核后，
仍须大于最宽照片的投影。原端格就算不适用这项距离检验，也必须保留在原顺序和保护范围中。

只读该段靠画面一端的 `B+2g` 列，B、g 为原光学宽核与过渡保护。按原供样的完整片基色域、
原测线与两侧扫描接触复核。未填补的片基须含唯一一条沿长轴厚 g、四连通且贯穿短轴原区的路径。
该区域覆盖所有原测线。复用短轴逐列核验时的原连通分量，整段复测列均须在共同列内，墙两侧的
实际片基均须通过与原内墙相同的重合及共同连续列检查。全部成立方可记录独立分离。接点只标记
两侧原片基的连接，不能当成照片起点，不能从中推断片头为空或直接删去任何保护义务。

原始见证点数 M，K 为格数，S 为 M、确认格数、原扫描片基段数与 K 之和。规划付
`16384+512S(1+K+M)` 次，保留 `8192+1024S` 字节，临时与保留合计 `65536+4096S` 字节。
按原光学墙合同付原色、色域及接触费用。复测像素数 A，贯穿检验另付 `(128+g)A` 次及
`65536+96A` 临时字节。短轴核验的墙总列数另计 `B+2g`，不重复读取上下边。

**沿已确认的端格画面核验边界**（报告 schema 414）。两套顺序及短轴带已成立时，取续读端
第二套的原画面格，沿短轴展开到原测线两端及两侧半个过渡核。保持该格长轴范围，全部像素
须在实测带内，重叠部分与原格逐字节一致。以该格为唯一父项，不增加独立观测数。

- 每个可用像素须离开三套片基色域一个色阶，至少一个通道高于片基供样上界两个色阶。
  三色低于扫描局部和宽核下界，还须离开扫描 RGB 与三项通道差联合范围。原画面格须全数通过。
  只在两轴过渡核均为完整画面的起点上取四连通，短轴核向上取奇数，任一核小于二像素则停用。
  每条原测线取同一分量上朝向该端最外侧的完整核，必须覆盖三个区域，保留整个核的像素角点。
- 只复核在每个版本中持续绑定同一原边的端格外侧锚点。完整保留两套原画面，先按原峰和
  模型外包预检，再按全部原峰、实际偏移、各版模型、最宽 W、最大斜率和双侧保护逐格反证。
  只要某版已解绑或改绑，就不能用早先的边界排除整份解释。不得据此取得接点或输出权限。
- 读区面积 A、色域总面数 F、最大单套面数 M、两轴核长 g 和 h、原测线数 T、读区长轴深度 D、
  短轴宽度 N。付 `16384+(512+32F+32(g+h))A+256T(1+D)` 次，保留 `8192+12A+512T` 字节，
  另计 `65536+512A+32MN` 临时字节。场景格数 K、版本数 V，端格预检另付 `64K(1+V)`。
  横向反证登记对每份绑定均复验身份、原峰存在及全部方向。仅对实际被质疑的角色构造位置，
  与首版绑定完全相同的原坐标及位移只展开一次，每版模型区间独立加入。登记量按每绑定
  24 加原峰数及原生与有效线域顶点数计算，展开位置的部分每单位 256 次，仅核对身份与方向
  的部分每单位 32 次，各候选格另付 128 次。临时上限仍按全部绑定预留。

**闭合短轴带与完整分隔的宽度反证**（报告 schema 415）。正向片道已有片头贯穿墙和独立分离、
两套完整顺序、独立 W 与 H、短轴带及贯通末格的画面细节时，复用片尾原测线和补线已登记的
有符号扫描边。按相同扫描背景范围，在原读及续读的整个深度检查全高像素，逐点复验这些
测线的原色判断与首次离开背景的位置。末段与短轴带共同覆盖至少一个宽核。包括孤立点在内的
所有非背景像素，短轴两侧加过渡保护 g 后仍须在带内，长轴保留它们与原带的较外端再加 g。
最外侧连续背景至少为一个宽核加两份 g。保留掩模，黄金另从原图复核。

片头从贯穿墙复测区的最外端起算，每道内墙的整段复测区同时留给两张照片。各格均须容下
格式最小 W。除原先独立分离的片头见证外，原见证、确认纹理、两套顺序、测宽取得的全部
画面核与续读端的连通画面格均须逐格包含。仅有此记录时只供反证。用于输出还须符合下文
原始片基贯通与整幅保护的全部条件。

只在内格原生直接锚点覆盖两个区域但不足三区时追加检验。至少三条原测线，每版同一个
相位锚点、同一物理线域、无接续或位移、无邻接、对边未绑定。按原峰两两各扩半像素求
同一条线可有的斜率范围，保留原方向、各版方向和直线域的全外包。原峰全部分别投影到
原参考线，再与原测量、保护区、绑定和各版模型合并。按至少设备最大倾角扩到实测短轴带的
两端。在最小 W 和半局部核保护下仍必然越过对面整道墙、各版对边模型在同一角度和保护下
也越过整道墙、且每个原峰在自己的测线上均容不下最小 W，才排除该解释。三区完整证据沿用
原检验。原图、测线或预算不全时保留竞争。

末段面积 A、深度 D、测线含补线数 T、格数 K，S 为原见证、确认格、测宽读数、T 和 K 之和。
付 `16384+64A+128TD+512S(1+K)` 次，保留 `32768+A+4096K` 字节，临时另计
`65536+64A+2048S` 字节。局部锚点原峰数 N、线域顶点数 P、原测线数 R、版本数 V，
在原登记费用外付 `64(1+R+V(K+1)+N(4+P+N))` 次。

**用分隔两侧的原画面复核单侧锚点**（报告 schema 416）。仅在上述闭合扫描成立、各见证
均有归属时使用。重读原测宽读区内已通过的局部核及已确认的画面格，保留原读数索引、
测线与父项。测宽读数沿用同一格同一侧的测宽身份。整格须与两套顺序的全部画面格不交，
位于实测短轴带和邻近该道分隔的最大间隙深度内。逐像素按续读端相同的片基色域、亮度、
扫描背景与通道差复验，任一像素不符就不用。从实际分隔外留两个半局部核，取完整格内
最靠近分隔的一个过渡核，短轴保留整格。不得由此增加独立测量数。

仅检验各版持续唯一绑定同一直接相位锚点、对边未绑且无邻接、修正或位移的角色。原测线
不少于三条且覆盖至少两区，物理域须逐线符合全部原峰。以设备最大倾角投影所有参考位置、
保护范围、原线域、各版绑定及模型。整个画面核在两份半核保护后仍落在照片之外，才复核原峰。
原峰在测线内按全部登记斜率外包传播，超出测线范围及半像素余量按设备最大倾角传播。若
每条原峰分别都不能保住该核，可排除这条边。若个别宽峰仍容许该核，则须在画面核原测线
和另一区域上分别用整峰及设备最大倾角证实冲突，并复核全部原峰投影交集非空。此时反证
只针对必须同时经过这些原峰的同一直线，记录全部强制冲突测线。原峰在其他解释中仍然有效。

原人工检查参考仅覆盖保留子集，且虽有共同高度依据、固定窗余量仍不通过时，闭合扫描可
在正式判断前触发完整历史集合的独立核验。保留原方案及其预算结果。仅有扫描范围或排除
部分成员均不产生输出资格。报告区分正式判断前核验与后续诊断，黄金另从原图重放。

K 为格数，S 为测宽读数、纹理计划格、已确认格与 K 之和。规划付 `16384+256S(1+K)` 次与
`65536+4096S` 字节。复核 J 格，总面积 A、解码总像素 R、总色面 F、最大格宽 B，付
`8192+64R+(512+32F)A` 次，保留 `8192+1024(J+K)` 字节，临时另计
`65536+4096S+64R+512A+32FB` 字节。每成员 V 个版本，预检付 `32(1+KV)` 次。
对原峰数 N、线域顶点数 P、原测线 T 和本侧核数 C 的单侧绑定，另付
`32(1+T+N(N+P+4)+V(2K+8)+C(8+4N))` 次，复用横向反证暂存上限。

**原始片基贯通与整幅保护**（报告 schema 417）。上述闭合扫描、首端独立分离及全部画面归属
成立后，逐道检查片头及内部分隔。仅用未填补的原片基，要求唯一四连通分量贯穿原片基
两端。两侧已登记的接触核须至少有连续 g 行对应，行内核的全部原片基均属该分量。长轴
两边各内退半个局部核后，要求厚度至少 g 的原片基仍有唯一四连通通路跨过首末原测线。
保留该通路的全部位置。两端未覆盖的最大短轴距离加一像素，按设备最大倾角折到长轴后
再加 g，向外并入整道分隔原读区。内部分隔两侧照片同时获得完整扩展区。首端扩展必须
仍在连续扫描带内，末端由全高逐像素的有符号背景复测闭合。没有贯通通路时保留原反证权限。

每个存活排列须独立具备 W、直接角色、同源模板和相符的宽高比权限，逐版核对原模型、
全部绑定、原物理线域、倾角及原始峰区间。带聚合支持的边须同时保留两组峰。原峰须在
对应格的保护范围内，唯末端扫描边可越过已证实的画面末端，其完整峰另加给每个排列。
不得有移位、接续、已撤销的绑定或未分配的画面。独立 H 必须在该排列原高度域内，且与 W
和两组上下边均无共享测量。仅处理上下边缺长轴投影资格而局部细化已闭合的情况。原搜索
超限仍记超限，覆盖全部可见高度，包括未列举的上下边位置。另并入两组实测上下边的全部
原峰和完整参考位置，即使测点在首张照片之前也保留。

逐格重放两组原投影，保留原始保护多边形和原预算所需信息。任一原多边形超源、采样域
受限、已饱和或任一标准角点超出对应格均停用。只有外推到贯通分隔之外或已证扫描背景
中的不确定位置才可由实测域排除。取整格长轴与整带短轴的笛卡尔积，连同全部附加实测
范围建立新保护，范围的计算不使用可用余量。每组单独以原 W 和实测 H 重建固定框并核算
预算。完整集合重证共同 W、H、逐格归属及共同窗口，再走整源判断。原人工参考与完整
排列共同输出并存时，各占一个提案位置，开发回放和生产沿用相同的总上限。

K 道分隔含片头，面积总和 A、最大单道面积 B。贯通付 `16384+(128+g)A` 次，保留
`4096+1024K` 字节，临时另计 `65536+96B` 字节。原边及其过渡总数 N，待用边数 E，
付 `8192+128N` 次，保留 `8192+512E` 字节，临时另计 `16384+512N` 字节。每成员有
V 版、D 处绑定、P 个线域顶点、T 条上下边测线、S 个搜索范围、R 条登记原峰范围，付
`4096+32R+128KV+128D+32P+32T+64S` 次。原主投影顶点总数加 4K 为 U，两组整格固定窗付
`8192+16384K+256U` 次与 `16384+8192K+1024U` 字节。M 个历史成员、L 个存活成员、
J 个原见证，选用前另付 `64M+512L(1+K)+128(J+R)` 次，保留通用序号和预算复核费用。

**两端扫描背景可测且分隔已登记**（报告 schema 372）。`native_registered_strip.py` 仅处理正向、
至少三格、点供样、每道分隔有双侧光学轨、两端各有一条全测线扫描边的完整分区。无未归属或
共享内容，每格跨度在 W 下限至过片距离上限之间。已有片端画面或另一套配对纹理时不混用。
从相同供样中心补齐局部核和宽核，重现每个原色。按原登记的片头片尾外侧条带重读所有像素，
中位数须与各行原记录相同，每条起点至少一通道在白端一个原码值内。全部外侧原值须逐通道
高于片基和内侧上界一个原码值。外侧中位色下界扣一个原码值用于整格复核。仅将两端实测极大值
加入光学轨背景上界，保留原下界，按暗画面相邻照片的双尺度接面和补充横截线复核首格高度。
扫描边、片基与照片边界保留各自的身份。

在原测线和中间测线上逐分区、逐八分段复核两端整格。重放原中位数，沿用完整三套色域、原像素
与二维纹理要求。保留每个原内容身份一次，要求单条中线投影序列、逐对整幅跨度及三区双向
完整序列均成立。仅在已绑定原边的全部阶段都与三区画面矛盾时反证。两墙间的单侧绑定也可按
原最小宽度规则反证。各方向和尺度合用同一批原像素时只算一份证据。

`native_registered_contacts.py` 从两条扫描边及首末分隔的内侧分别向照片读取，范围为间距
上界向上整格再加一个宽核，四段不得重叠。原局部中位数直接复用，仅补齐缺行和宽核。内侧
从墙内完整格开始。外侧首个三色均低于或等于片基上界的格须在扫描边原区间两端各保留一个
格的范围内。若其后还隔着暗带，所有原测线在两个半径上都须有同一段等色平台，至少两通道
为零。首个过渡格之后须完整恒定一个宽核，延续段各通道距原色不超过一个原码值，仍须至少
两通道为零。至首个完整片基局部核至多再隔一个宽核，仅首个过渡格可部分超过片基上界。
平台及其过渡区不因此移出保护范围。

每条测线均取连续片基首次离开处。画面侧首个局部核须过半离开片基，局部核和宽核三色均值
各自高于片基局部核一个原码值以上。强通道还要求局部两侧全部颜色分离、前后一个采样间隔内
存在同向跃升，均超过一个原码值。两半径接面相差至多一格，每区至少两条测线有相同两通道
通过，至少一条三通道通过。保留全部接面，向两侧各扩一个完整局部核加一格。宽条带的两端
均须属于同一允许线域。保留全部测线和线域两端投影包络。四个独立接面按首末两张成对，
各自与物理 W 域相交，两份区间须相容且分别保留。

两份 W 成立时，朝外的错误绑定还可按相反一侧的实测接面核对。将全部原峰、线域和各阶段
绑定及模型的角度包络投影至中央一或两列，到相反接面完整包络的最大距离加保护仍小于最小 W，
且三个区域均有与相反接面分开的画面反证，才可排除。该格不得有相邻实测调整，远处分隔仅允许
同序号、原双边身份已登记的正间距。未测到两份 W 时沿用全短轴投影到原墙及无邻接规则。
这组事实不直接给出格网、片夹、短轴选解或裁切资格。复核在原分隔工作池预付，保留既有序号
判断额度。按原条带像素、测线数、颜色平面及完整画面格计费。全部中位数同时保留，原像素
分区工作区按单条测线单个读取段的峰值预留。报告回放复算原计划，黄金验证另从 TIFF 重建。

**同一条边的倾斜方向与首格位置**（报告 schema 373）。上述登记分区同时具备两份独立 W、
首格 H 和三区双向完整序列时，允许以下两项原图反证。均不直接授予坐标、尺寸或输出权限。

- `native_guarded_lattice_scene.py` 先执行原完整角度包络。内格各阶段始终绑定同一原始
  定位边、无邻接修正、无位移或连接约束时，另核验一条直线在各处的倾斜方向一致。逐一保留
  原峰、保护区间、线域顶点包络、各次绑定及模型在两参考线上的区间，再向两侧各扩半像素。
  以实测角度、线域及各次拟合的最大绝对斜率核验完整画面格。每区取通过严格分离的最靠外两格，
  六格的原内容身份、测线和列范围不得重用。对每份位置区间分别复核正、负斜率，两者均含零，
  每侧至少覆盖 4° 及实测最大斜率。每种组合都须有至少两格在该方向的全角度范围内越过整条
  保护带。保留两组三区见证。按画面格数和所有位置项数线性预付，原始像素只读一次。
- `native_registered_contacts.py` 仅在首格两边从未绑定、各版起点完整区间均在源外、正向
  零原点且周期偏移为负时检查首格。各原锚点须以短轴中线为参考，首道间隔无实测调整，远处
  仅允许已登记的正间隔对。即使从周期允许的最靠内极限起算，加上全幅半高的最大倾斜位移、
  半像素与保护带，起点仍须早于每条实测扫描背景的末端和首张照片的起侧包络。另一边在中央
  一或两列也须完全早于实测结束包络。分别核对从周期极限按两份实测 W 上界外推、从每份
  原始相位及起点按完整格式和过片拟合 W 上界外推、以及各自的原结束区间，补足最大倾斜
  带来的宽度与采样误差。任一阶段新增首格绑定、跨回源内或不再严格分离，均保留该解释。

两项沿用完整竞争工作池，按原扫描背景测线、线域顶点、版本和登记边对预付。逐条保留原始
历史及校验失败，回读从各成员原始变体和登记的原图事实重建。原始解算失败不构成反证。

**首末测宽与整幅保护**（报告 schema 374）。上述正向分区已有首末两份测宽、首张独立高度及
完整纹理序列时，`native_registered_strip.py` 复用原条带，在每端的最短连续背景深度内仅补读
未覆盖的列。首行所有列须有同一通道距白端不超过一个原码值。补读像素三通道均不得低于
该端已登记的原值下界，或高于其上界加一个原码值。任一位置不符即在该行之前停止，再退回
一个过渡间隔。不得越过未测区域，暗带及两分区之间的全部间隔均保留，间隔同时保护到相邻两格。
每格须能容纳最小照片宽度和全部原生纹理。每道分隔的原边对必须完整，每条边仅属一个位置，
逐一还原全位置、连接保护和各条原始峰区间的包络，两侧再扩半像素，均须留在所属分区。

- `template_initial_projection.py` 与 `template_phase_refinement.py` 可给尚无投影或原直接
  约束秩为三且格点冲突的成员补做一次固定格网核验。要求原残差、片夹、源域及锚点上限通过，
  原成员无邻接调整，首末照片朝内边均已绑定，至少一组原双边齐全。复核模板、原始绑定、
  测量输入及源域，当前作用域仅提供登记测量。重新推导所有双边的正间距和原序号，保留早期
  直接权限。内区沿用全测线包络，两端按完整过片和间距可达范围向外扩展。只接受原格序、
  已登记边对和分区限位都保留的格网，不沿用后期解或裁掉源外义务。原失败仍在账。
- `template_bracketed_output.py` 的 `RegisteredEndWidth` 核对每阶段全部绑定、原线域、
  偏移、连接保护及拟合角度在整幅两端的投影，包括后来换掉的边。各自保留在本格，端格
  绑定须与实测接面相交，最终每格至少一条绑定。独立 W 取首末两份测量的外包络，规范值须
  同时落入二者、原物理域和本成员过片拟合域。仅补足原测宽未闭合，或完整包含原直接格点
  区间且原规范值也在两份测量内时重新核验。保留原判断及全部原始身份，重新求本成员的短轴。
- `template_phase_output.py` 仅在全部短轴成员及局部复核完成后，按整幅扫描短轴规则另证输出。
  本格未截断的原长轴保护只可并入与之相交、同位置且身份相同的原峰尾部，须先包住本格
  全部纹理。再加入整幅实测范围和双侧分隔。对每个存活成员、同序号交集和共同窗口复核
  画面覆盖、首末 W、实测 H、固定尺寸与预算。短轴覆盖不能替代独立 H，也不选定某个拟合。

两端补读和分隔峰复核沿用原分隔额度，按缺列像素数、已存条带长度、原测线、边数及峰数预付，
保留新增原值并按同一计划回放。完整竞争池按成员数和登记输入、接面顶点、测线及原边对数预付
身份核验，原格网重建上限不变。历史线域每顶点另计 32 次，每条分隔边的成员映射另计 64 次。
完整报告从原作用域、原测量和原始尺寸判断重建，黄金验证另从 TIFF 核对。

**暗带多于片间分隔时的格序复核**（报告 schema 358）。仅当至少三格、单一原片基供样、原边
共用短轴中线且没有片端供样时，复用连续行区间内逐测线的原始两倍 RGB 中位数。缺少任何测线
的行不得参与。仅在距两端均至少为 W 下界、长度不超过原间距搜索上界的片基段内，用各通道
跨测线中位数之和定位连续低谷。核宽为两个宽核向上取整到整行，至少四行且不得超过间距上界。
每段取总和最小的首个核。按正反两向依次取能与前核相距至少 W 下界的最早、最晚核（按最远端
计算）。两向必须选中完全相同的格数减一个核，相邻核最近距离不超过 W 上界加两倍间距上界，
并有且只有一个核包含原供样所有读数。低谷和间距只安排原图读取。报告保留全部原片基段。

逐核复核两侧光学接触、供样绑定和逐格原图分区。确认后无共享或未归属内容，各区须容得下最小 W。
在完整内容格中心列按下述原色和两种尺度检查纹理。两向各自构造覆盖全部格数的完整画面序列，
相邻整格最近距离须严格大于 `D=W上界/cos(4°)+2(g+T×tan(4°))+1e-7 px`，T 为短轴长度，
g 为半局部核。先按几何可达性双向剔除无法接成整条的格。再按最早结束或最晚起始顺序，
每批至多读原测线数个格，整批预付、复用已读成败，取首个合格格。第二阶段额度不足即停用该证据。
两链不能复用内容身份和格，同序号两格若相距超过 D，说明可能存在额外照片，也停用该证据。

每张在两格各自向两侧延伸 D 后取交集，再与原分区及逐测线范围分别取包络，保留源外范围。
仅允许在完整原边变体均超出包络时反证错误绑定。原暗带、初筛见证和两次遍历不给场景角色、
片夹外缘、尺寸、直接边或输出资格。回放重建相同读取次序、扩展范围和全部反证。

**暗画面与片基相近时的格序复核**（报告 schema 367）。仅当跨测线供样唯一、每条供样的长轴
区间相同、原边共用短轴中线、无片端供样且原定双侧对比缺证时，`native_transverse_strip`
复用单段内全部未合并的原始中位数。原测线的局部条带不得重叠。在供样两侧，从距供样至少
一个间隔上界到 W 下界减去一个间隔上界之间，各取首个完整宽核。每个采样格三通道均须比
所有供样原像素及本测线供样各格的最大值高出一个原码值以上。每区至少两条相同测线两侧通过。
逐位置、跨全部测线重算连续片基段，至少四个采样格，不得用邻域内的其他位置凑齐。
沿用上述双向选核、光学连通、分区及两条独立画面链的全部要求，另有以下内容核对。

- 分隔上的内容格只有在仅接触一道分隔和一个相邻分区时才可保留，仍标为未定，同时扩展
  两张照片的全部原测线和保护范围。不得用它补齐任一侧画面或纹理链。
- 所有未定内容和缺证区的可测格检查后，若整条仅缺一张照片的一个区域，可逐格与同形片基块
  比较。长轴取不超过局部核的最大奇数，短轴分别取不超过局部核、宽核的最大奇数。
  片基在供样的每条测线取遍全部长轴偏移。画面须在核间，避开分隔。只对首个局部中位数
  有两个通道超过对应片基上界两个原码值的格补读宽核。相同两通道在两尺度均须通过，
  三通道均低于全部片外下界至少两个原码值且不取等号。保留原色，复算局部中位数。
  补读失败不换格。该格及其来源均不能参与两条纹理链。
- 只对各阶段在同一角色保持相同原锚点的解释，检查所在照片的两条独立画面链。
  合并所有阶段的模型区间、原峰、直线、偏移和位置保护范围，按至少 4° 及实际最大斜率投影到
  整个内容格。取所有模板及过片拟合的最大 W 并补偿倾斜，另加两侧半局部核。仅当连内容格
  中任一点都无法归入该照片，且分离超过 1e-7 px 时才能反证。缺峰、缺登记或预算不足保留解释。

沿用原图分隔及完整竞争工作量上限。按原色数、测线数平方、条带格数及色域面数预付计划，
按全部同形块像素、分隔原色和内容格预付补读，按所有锚点位置数与待查内容格数之积预付反证。
回放重建选核、双侧读数、共享内容、补读原色和原锚点冲突。该复核不给直接边、尺寸及输出资格。

**跨测线供样两侧的暗部接面**（报告 schema 369）。上述完整双向画面链和三道光学分隔可在同一次
原图测量中触发独立复核。原光学接点仍须保留。只在两种半径都处于未经修补的原片基列内、每条
测线每个采样格均有过半像素属于同一片基分量时，沿用原局部中位数。两张内格照片各需至少两条
不重叠的连续画面测线。各线全部连续脱离片基超过一个原码值的区段中，达到 W 下界者须唯一且
不超过 W 上界。全部合格区段同时用于定位，端点差不得超过一个局部核，四个补读区互不重叠。

四处分别在端点范围前后一个局部核内，用原局部条带和新宽条带检查双尺度明暗变化。每条测线
都要在同一位置有两色同向跳变超过一个原码值，两种窗口三色均值差同向，平均差超过一个原码值。
局部条带向外须连续接到原片基，宽条带接面外的宽核也须在片基内。每区至少两条测线有两色完全
分离且至少一条三色完全分离，供样路径也需两色完全分离。每条线保留全部过渡位置和实测路径端点，
两侧各加一个局部核及一个过渡间隔，覆盖最大斜率下的测线宽度。全部测线共同约束直线域，用中线
投影分别测量两格 W。各自完整区间以及双向画面链仍须通过原独立宽度检查。

只反证各阶段均将同一直接原峰绑定为同一相位锚点的解释。合并其全部阶段模型、绑定、位置保护、
原峰及对应像素两端的物理线域，与同测线全部接面区间及中线包络比较。两者相隔须超过两个半局部核
及 1e-7 px。任一测线缺失、存在物理偏移、区间可相交或预算不足均保留该解释。四面测量不消除共享
内容，不授予 H、短轴归属或自动输出。原色、各测线双倍中位数、完整候选位置及直线域从同一 TIFF
回放。原分隔预算按测线数、双尺度样本总数、色域面数和条带数预付，保留失败补读。历史成员按
阶段数、全部原峰和直线域顶点数计费，沿用原总量上限。

**暗部接面的独立高度和逐格可见范围**（报告 schema 370）。仅在上述四处接面和两张照片各自的
宽度均已成立时，沿用首张的双侧高度测量。首张有读数但不能确立高度时，按同样的宽核、最小 W
和最大倾斜，在第二张照片完全位于画面内的测线上独立取样。从两侧扫描背景进入连续片基，再测量
首次三色上升，保留原先的双尺度方向、位置与颜色要求。原测线有缺口时，在相邻原测线间按不重叠
宽核能容纳的最大等分数一次补齐。原测线至少两对成立，原域三区各至少两对，首末有效对之间超过
原域一半，相邻有效对距离不超过原步距。全部成功的单侧及双侧读数共同拟合上下两条物理线域，
向原域两端投影，完整高度须在先验内。首张已有的任一有效成对读数加双侧过渡间隔后与此高度
冲突时停止。该高度只用于共同尺寸，缺读处不能据此获得坐标。

逐列从两端量出三色均在白端一个原码值内的连续扫描背景，首次离开即停止。每道分隔复核整个
原始片基核心与两侧背景前缀。两端所有原测线均须有一个宽核的背景，从首次离开起一个局部核内
三色须全部离开白端两个原码值，且保持一个宽核。保留整段过渡。每格从原始连通分区向两侧包含
完整光学接点，首末格纳入整条扫描最早和最晚的可见像素及过渡间隔。以全短轴最大斜移和过渡
间隔扩展逐列查询范围，保护本格所有可见行再外加过渡间隔。共享内容保持未分配，同时核对前后
两格完整包含该像素格。双向画面链、原纹理格和四个接面向输出两端的完整投影也须全部保住。

只接受正向、两端锚定的已校准格网。早期未投影记录只能按原有同源登记合同独立重算。各成员
分别用两份实测宽度的外包和相同代表值建立 `measured_transverse_pair`，核验原准入、邻接、
原生与格网关联。短轴须已由单侧直接观察和这份 W 的相关比例推导唯一闭合，纵向覆盖获权，
登记集合完整，独立 H 落在该成员的完整 H 内。比例推导没有独立秩。局部细化仍未闭合时，逐格
保护完整可见范围，不能借此删除细化解释或替换成员原有短轴。保留所有阶段的实测边、物理偏移
和倾斜角点。仅对首末锚点共同约束且没有局部过片变量的格网，未绑定的同侧边与端边之差严格
等于格序差乘步距。用该等式和完整端边区间向外取界，保留 1e-7 px 容差。若原代表点不在其中
则失败。原始输出和扩大保护后的输出各自核验余量，再核对所有存活成员的同一固定窗口及整源判断。

补读按原高度采样的测线数、像素、色域面数和核宽预付，保留所有原值和失败记录。逐列扫描复用
既有全片前缀读取，长轴 L、照片数 N 时额外预付 `8192+128NL` 次，终端按实际扩大后的像素数计费。
各成员复核按全部阶段角色数和原生线域顶点数预付，共同范围另计接面顶点及共享格检查。任一预算
不足均不能提供缺失的资格。报告重放原片基分区、全部测线、尺寸、成员保护范围和共同窗口。

**同一对内格的分隔留白**。上述跨测线实测四面并独立确认高度时，`frame_extents` 保留双方
覆盖整道接点的原始读取范围。只有这两格的长轴允许按各自画面计算 `paired_limits`。原测线
逐条对应，四面均把所有过渡位置区间和联合线域在整个传感器两端的投影取并包络，相邻包络
须相隔超过两倍过渡间隔。两格分别按未测两端距离及相邻测线最大间距的一半取最大值，按
最大倾角向外取整补足斜移，再纳入整块连通分区、各测线原范围和双方共有的全部内容格。
超出原读取范围或不足 W 下界时整对保留原范围。另保留原范围内一个过渡间隔。

对每格，将两面联合线域各自投到传感器中线，两个区间中点之和只用来判断哪侧偏宽及可减上限。
只收窄偏宽一侧，另一侧、短轴和其他格保持原约束。再逐成员加入各阶段的格网、实测线和
绑定保护，按原始范围限制最终中心，重验全部角点、共享格和余量。若偏宽侧需保留，不能转向
另一侧取空间。原光学分隔预算按格数、测线数和四面顶点数之和 U 预付 `8192+512U` 次、
`16384+1024U` 字节，其中保留 4096 字节。沿用原测量，无额外像素读取。预算不足保留整道接点。

**供样分隔两侧的独立测量**（报告 schema 365）。上述双向画面链完整、原供样只在一道内部分隔
中时，另取这道分隔和左右相邻的两道分隔。三处均须与原片基连通，覆盖所有不相交的原测线条带。
每个完整采样格均有连通像素，任意完整局部核和宽核内均须过半。复用既有两倍 RGB 中位数，
从 TIFF 补读初筛遇到失败后未读的格。保留缺读位置的原始补测值，回放不得改动先前读数。

以供样分隔中点划开两侧，对每张照片从两端向内找首次离开片基的位置，不跨过弱峰。每条测线
均须在两个尺度上三色同向、平均差大于一个原码值，至少一色完全分离。画面侧局部核须全部
离开片基，两个尺度的中位数都要与片基和扫描外部区分。每个固定空间区至少两条测线三色完全
分离，全部测线在 ±4° 内存在共同直线。位置保留每条测线首次接面两侧各一个完整局部核。
同张照片两面之间须有至少一条连续脱离片基的原测线，两条画面链的同序号内容格都须完全在内。
四面严格分开，实测两对宽度的下界均须高于先验下界，且两区间相容。

按源顺序取这两张照片中的第一张，在最小 W 和最大倾角下仍完整位于照片内的原列测量 H。
沿两侧连续扫描外部、首段完整片基和第一次向内上升核验。首个混合格若只有两色完全分离且
三色均上升，或紧接首个完整片基核且三色均超过该核极大值一个原码值，须在紧邻下一格三色
再各升超过一个原码值并通过完整检查，保留两格和后续连续上升的全集。局部核和宽核须相交。
原列两端都须成对，各区成对列过半。等距原列（步差至多 1 px）缺对时，仅在缺对列两侧
分段等距补测，相邻中心至少相距两个完整宽核足迹。真实成对列间距均不超过原最大步长，
原始及补测的所有单边读数也必须符合全体边线，H 全域落入先验。缺证保留原读数，不替换失败列。

逐成员核对原绑定、每个原峰、物理直线、保护范围及所有阶段的模型。取两张实测 W、各阶段
模板与步距拟合 W 的外包络，按过片距离和累计邻接修正从每个已登记锚点投影到短轴中心像素
足迹。仅当全部可能位置加半局部核后仍落在实测照片内侧，才反证该排列。另可核对无邻接
修正、所有阶段不变的完整原测线对边锚点，保留所有跨中心原峰组合，在容许最大宽度及倾角下
仍够不到照片才反证。缺失原峰、绑定不符或工作量不足均保留竞争。两对 W 和另一方向独立
测得的 H 可供共同尺寸核对。它们不授予排列、上下边或输出权限，原保护范围仍有效。

沿用原图分隔及完整竞争的工作量上限。补读按全部格数、核像素数和片基色域面数预付，
保留每格至多 24 字节补读编码。原列和补测列分批预付两个方向的完整像素块、原列、双尺度
色域计算及累计列数平方的边线工作。反证先按格数与变体数预付筛查，再按所有锚点的原峰、
直线顶点、角色转移与跨测线组合预付。回放重建同一批原始接面、补测顺序、尺寸、反证与预算。

**实测分隔外侧与整条保护**（报告 schema 366）。供样两侧的宽高测量和双向画面链继续独立成立。
在左右外墙各自唯一的连续片基段末端，对全部原测线复核从画面进入片基的过渡。局部核和宽核
都须有同向响应，至少两个相同通道从画面到中心片基确有下降。不得跨过断开的片基、另一条
不连续的边或扫描外域。至多缺原测线允许的一个格距，各区均须过半，过渡的完整范围须夹住
中线且有共同物理直线。两侧接面间须留有实测片基和两份保护量。只有每个历史变体均以同一原边
绑定两个相邻角色，原峰、直线和模型在共同参考线的全域加保护仍够不到另一面时，才反证共边。

实测两张内格、两道外墙及各格双向独立画面后，从原图两侧逐列向内读。只认从源外缘连续的
三通道最高原码段，遇到第一个偏离像素即停止。各道墙的两端都须与实测的扫描外缘前缀相连，
允许保留至多一个宽核的过渡区。首尾所有原测线均从源边开始读，首个偏离位置之前至少有一个
宽核的连续外域。跳过过渡核后，局部核和宽核内须分别有过半像素的三个通道都低于满值超过
两个原码。整条非外域包络再外扩过渡核。保留所有不规则突起，不按拟合直线剔除。内部各格取
原始连通分区，首尾加上实测外缘限制。用于反证的扩大分区仍独立保留。

正向序列中，原残差、片夹、源域、锚点上限均通过，尚无可用投影且无已登记邻接时，可复核唯一
亮带冲突。亮带的两条直接边和原冲突位置都须在已证实的外墙内侧，且有对应的内侧接面。
两张内格各自同侧的直接边必须有独立角色资格、正确极性且位于实测接面。仅这两条原锚点
参与新 Grid 定位，秩必须为二，不能改槽位。核验首末原边及每个绑定与两条画面链的对应关系，
保存全部原边、原峰、倾斜投影、原模型和有争议的两条边。已有边对须与实测宽度相容。
未绑定的推算区间与该格真实分区相交，消费 W 重建未绑定角色区间时仍须服从原 Grid 的逐格
光学约束。已绑定的原生线不适用此限制。原记录不得被新拟合改写。

仅当新定位的 W 因无宽度闭合而缺失，才可用 `measured_interior_pair`。保留原 W 结论，
所有实测宽度和共同代表均须通过原尺寸核验。Cross 只能剩一组直接边，唯一阻碍为无法沿长轴
推广至整条，成员、全部作用域、投影和局部复核完整且无比例、反证或其他否决。上下边不外推，
以独立实测的整条可见范围追加保护。原投影及预算须通过。逐成员合入所有原边、已投影模型、
实测接面与整格可见范围。完整竞争集合再逐格核验两条独立画面链、原见证、共同尺寸、全部
固定窗口、预算和整源判断。原图复读与报告重放均须核对原始分隔、两端读数、逐列深度和费用。

沿用原有工作池。长短轴像素数分别为 L、T 时，逐列检查预付 `32LT+512L` 次访问，保留
`8192+32L+512N` 字节，N 为格数。两端原测线合计 P 个像素时另付 `8192+128P` 次访问和
`8192+24P` 字节保留量。补测前预付端面、连续片基段和全部原色核费用。逐成员预付每个角色的
原测线、登记记录、宽度与历史模型检查，并沿用完整竞争总上限。缺额时不给共同输出资格。

**一端不足整格的原图复核**（报告 schema 357）。单一原片基供样、至少三格、恰有格数减一道
完整分隔，且各道两侧均量到相同的扫描外域颜色时，可复核 `terminal_strip_spans`。只有首格或末格
之一的分区短于最小 W，其他分区都容得下最小 W，原始分区与确认分区范围一致，无共享或未归属格，
才允许建立 `terminal_texture`。在原测线及相邻测线间向下取整的中点，逐处读取真实片基掩码。
附加列只查分区与纹理，不补原峰。所有原边的参考位置必须是同一短轴中线。

按各区八等分，在每一段每条测线上至多保留两端各一个完整内容格。已有原色中位数须一致。
逐像素至少一通道超过原片基最大值另加一个原码值，至少一通道低于外域一个原码值以上，并有
二维纹理。通过初筛的整批读数再核对每个像素和原测线两种尺度的中位色与三套片基色域的分离，
原测线所有通道均须离开外域。两阶段分别预付完整工作，后段额度不足时不使用任何初筛结果。

以短轴中线为基准，令 `s=tan(4°)`、`L=W上界/cos(4°)`，短轴长度为 T，半局部核为 g。
每个整格向两侧各扩 `g+s×该格至中线的最远距离`。按扫描方向逐张选与上一个整格严格相距
超过 `L+1e-7 px` 且结束最早的整格，须构成同一条覆盖全部照片的链。每个原内容身份只取一次，
先取链中格，再按原图位置和测线顺序补入其余独立读数。每张须有三区独立画面，每对相邻照片还须
另有整格间距严格超过 `L+2(g+Ts)+1e-7 px`。各项核验可共用原读数，证据不重复计数。

上述纹理链本身只为完整竞争账本提供内格宽度矛盾与已绑定角色反证。外向角色仍须通过上述最小 W 核查。
端格朝向相邻照片的一面若只绑定一条宽核材料边，全部变体均无邻接，才可复核该绑定。所有原测线
须有同一已完成查询、同轴、同尺度、同向的原始材料响应，原峰、物理直线域、偏移、模型和全部
变体的联合包络均须与三区画面矛盾。保留原始像素、完整测量及费用以供重放。不能由分区短缺推定
扫描截断位置，也不授予照片尺寸、格序锚点、片夹准入或输出资格。

**不足整格时的可见画面保护**（报告 schema 364）。已有完整纹理链时，可以再分别核验以下原图事实。

- 对两道实测分隔之间的照片，沿原 Cross 测线在长轴两侧各取一个宽核内的完整半局部核格，
  从最外侧纵向测线越过一个过渡间隔，向外读两个宽核内的完整格。三个相邻格必须逐像素高于
  片基至少一个通道、所有通道低于扫描背景，各留一个原码，具备二维结构且离开片基原色域。
  向外一个宽核内须接到共同的整局部核连续片基中位色，读区内不得重新连到扫描背景。
  中间格只核验连续性。仅当整条弱线的全部可行状态都会排掉两个分离格时，才能按全图固定
  anchor 的原规则反证可选角色，原解释及反证前后的拟合预算都保留。
- 复用分隔的原始测线中位色。紧邻完整宽核片基的实际退出点至多隔一个混合格。双尺度同向跳变
  在三个通道的连续区间交集必须包含同一分隔前沿。保留全部合格接点，必须跨三区且只匹配一条
  原生物理线。局部边接回时，原测线无遗漏，新增测线须来自同一次完整原峰查询。每线只许一个
  同向、梯度达标、两侧灰度均值同向且物理区间相容的原峰，所有原峰及实测带两端须共同满足
  一条直线。沿用原生分区接面权限，不缩小原边区间，不用未接回的弱峰推断坐标。
- 至少五格，独立取物理第二格与倒数第二格。各自两端须有跨参考中线的三区接点，全部采样带
  支持同一条各自的物理线。以每侧完整位置包络作差，宽度下界均高于设计下界，两组区间相交。
  共同 W 及每个成员的 W 代表都须在两次实测范围内。H 继续独立取自全部成员一致的直接边对，
  全部 Cross 范围投影完整、局部复核闭合、原生与 Grid 关联及各项权限通过。
- 仅当原始及当前片夹失败均只涉及同一个未绑定端点，其他所有准入通过，且历次完整模型区间均
  在真实 TIFF 同侧以外，才核验短端可见域。保留原片夹失败及源外保护。内侧对应边须在全部原
  测线上接回同一道分隔，另一端须有独立直接边。沿短端整个分区逐列读取两侧精确扫描背景前缀，
  包含原分隔接点并向外保留一个过渡间隔。历史记录早于分区测量时仍按原源域独立核验，已有
  分区须完全相同。各个原始固定窗口与最终共同窗口均须覆盖短端全部可见范围、中间格完整分区、
  两份宽度实测和所有阶段原边在倾斜两端的外包络。保留各自原投影和预算，逐格核验原画面见证。
  以上条件不确认图外照片的真实起点，不新增或删除曝光。

纹理整批先付射线及每套色域三个法向的逐像素检查，按色域分别计入全部未分离像素与全部平面的
复核费用。短轴连续格先付完整条带、全部中位色和候选筛查，再按去重后的所有待验格、每条可能
的弱线预付整批开销。长轴接面按分隔数、原测线数、原峰数及直线域裁剪后的最大顶点数预付，
每个接面最多检查两倍接点数的原峰直线相容性，超额不授予该接面权限。逐列读取沿用原分区外缘
的访问和内存计划。每成员额外核验按 `4096+256×历史角色数+64×直线顶点数` 计费。所有计划共用
原有额度，完整回放核验原峰、原像素读数、输入顺序、角色、输出投影和工作量。

**从片基复核内格短边**（报告 schema 355）。上述六条完整区域链已确认且每格都有独立的
三区画面时，`native_stripe_face.py` 复用原分隔的全部原色测线。只检查有前后两道分隔的内格。
各道分隔须有一整行连通材料同时穿过全部测线，落入分隔的每个完整采样格的中位色均须属于
原片基色域。从分隔向照片内部最多走一个格式间距上界，只查各线第一次离开片基处，不越过断点选峰。

沿原法向步长 g，局部核和宽核均向上取整至完整采样格，分别记为 A、B。切点两侧各隔一格，
每个核内的画面侧均值须逐通道高于片基侧，三通道平均差超过一个原码值。同一通道在全部测线上
须同时满足两个条件，即宽核内画面最小值高于片基最大值超过一个原码值，相邻两格的实测跳变
同向且超过一个原码值。沿同一通道各向外只纳入相连且同样合格的跳变，最多各 A 格。
位置只取相邻采样格中心之间的区间。逐通道以每条测线整个采样宽度的两端裁剪同一个原物理直线域。
所有合格通道须只对应一条同向原边，且各通道的交集也须能由该边的同一条直线穿过。

该原边须是已有两区支持、单一角色的直接边。原峰须来自同一已完成的查询，允许与全片查询
搜索范围不同，原 lane、轴、两轴比例和全部测线必须相同。按分隔序号、方向和实测侧登记
`stripe_faces`。单凭该事实仅可恢复原角色为局部边，保留原保护范围，不恢复绝对相位锚点。
不从同一信号再取得一份尺寸、邻接或输出权限。每份报告均从已保存的中位色、片基连通、
原峰和测量范围重建，黄金另从原图复验。没有共同尺寸或共同安全窗口时仍转人工。

令 T 为测线数、L 为每线格数、P 为片基色域面数、F 为内格两侧总数、E 为原边数、
V 为原线域顶点数、U 为 1 加原边数及其原峰总数、Q 为每份查询的 T 加过渡数之和。
检查前在原源池预付 `material_face_sample`，访问上界为
`8192+64Q+(64+16P)TL+F[T(32L+512AB)+384T(V+(4T+1)E)+128T(V+4T+1)+128U]`。
保留 `4096+F(2048+512T)` 字节，另计 `8192+128TL+32PL+1024(U+V+T)+256Q` 临时字节。
缺额不作关联。

**两张独立宽度和原排列复核**（报告 schema 356）。`native_stripe_width.py` 按扫描坐标从小到大
量前两格。六条区域链须逐格对应完整分区。第二格起边须有全部测线的直接原边，末边须通过上述
第二道分隔的全条复核。第一道分隔向前取每线首次离开片基的三色接点，须有连续至少四线、
跨两个独立区域且测线完整宽度分居中线两侧。每处须有唯一原峰，来自同一已完成的查询，原峰
方向、梯度和色调均通过原阈值，灰度两侧均值差大于 1。原峰物理区间和三色接点须容纳同一直线。
宽度取原色接点外包，原峰只核验身份，完整物理误差另在共同窗口中保护。

从首格末边按物理 W 全域和最大可测倾角反推片头搜索带，两端各增 `A+B+2` 格。收集所有满足
完整片基核的三色入口，同线出现两个即停。须有连续过半测线，横跨三区和中线，覆盖首格末边
的全部支持线，至少两个通道与唯一原边共同相交。两条起边的每个原峰都须有同向双侧色调差
大于 1。灰度梯度方向相反时仅接受梯度低于门槛、色调已过门槛且峰点在全部对应颜色交集内的
色调峰。四处不得共用原峰、边或原始证据组。各相邻接面之间须相隔超过 `2(A+B+1)g`。
保留实测接点与原边完整位置、保护外包。每对 W 下界须严格高于物理下界，上界与物理域相交，
两份宽度须相容。共同 W 由两份完整宽度按原尺寸合同计算，H 仍由各解释独立确认同一对实测边。

首格靠近中线的已核验纹理格至末边最早接点之间，逐像素复查横跨中线的完整矩形，每点至少
一个通道高于片基最高值两个原码值以上，三个通道均低于扫描背景下限减一个原码值。
只有全线同一直接起边在所有变体中均为原锚、另一侧未绑定且无邻接时，才计算反证。中线原峰
两两投影、原物理线域、保护范围与每种模型的并集上界加最宽 W、局部保护和 `1e-7 px` 后，
若仍小于最后一个完整画面像素的近侧，方可排除该起边。

同一已登记范围内，若早先的三约束投影只因第二格末边缺资格移除了这一原锚，可用新增物理
测量重验一次。原始及投影后的残差、片夹、源域均须通过，保留各自完整输入和全部历史成员。
不动其它角色，不引入邻接或 Grid。两份原模型都须覆盖首格末边实测区间。沿用初次登记投影
的工作与存储预付，只允许原绑定原样通过，原事实中仅该边可增加登记的接面依据。旧投影仍
参与反证，重验失败不能删除原解释。每份存活解释的原始与最终边对须对应相同三条原边。
请求框须完整落在源内，容纳各格原始见证、所有纹理格、四个实测接面、连续画面、首格末边
原峰物理区间以及旧投影每格两端完整模型区间加局部保护。仍执行逐成员预算与整源 Gate。

以 R 表示登记原峰、确认画面格、原边和原边峰数之和，D 为片基窗口数。
在原池预付 `material_face_plan` 的 `8192+256(R+D)+1024T(V+(4T+1)E)+T(32L+512AB+4096T)`
次，既有工作区外加 `32768+2048(R+V+T)` 字节。新增 M 个中位色格、Z 个画面像素、
原片基十六进制长度 J、测线宽度 C，`material_face_width` 另付
`16384+128Z+M(128+32P+64gC+512A)+256J` 次，保留 `16384+2048T+24M+12Z` 字节，
另计 `128Z+32J+M(256+64gC+32P)` 临时字节。原边有 N 峰、K 个线域顶点、Y 种变体和
F 格时，中线反证计 `128+64N²+32[K+Y(F+1)]`。共同窗口在原分区核验外，对每个历史成员
另核 `256(F+1)` 次，每个纹理格 32 次。报告按登记的峰、原色、中线矩形、原成员与费用重建，
黄金验证另从原 TIFF 复测。

令 B 为带数、T 为原测线数、J 为每侧增加的测线数、R 为原过渡数，`A=(1+T+2J)B+R`。
横向安排预付 `8192+512A+32B×bit_length(B)` 次、`16384+512A` 临时字节。曲线各线格数
总和加原色样本数为 S，对比预付 `4096+128S` 次、`8192+64S` 临时字节。N 个内容格、
P 个分区，`U=N+32TP`。三区计划另付 `8192+256U` 次、原工作区外 `1024U` 临时字节，
保留 `4096+1024P` 字节。沿用原取色、墙、纹理读取、分区与历史反证计费，原序号检查优先。
普通报告重建顺序和原始读数关联，黄金另从原 TIFF 重测。

从原分隔余额分段预付，预留后续序号检查。N 个原内容格、T 条原测线、P 个分区、B 道墙、
D 条供样线和 E 条原边，计划计 `8192+256[N(2T+1)+PT+BD+E]`。供样数为 M、供样墙像素为 A、
两个核宽之和为 K，片基计 `8192+32A+128M²+64MK`。两端共 S 个取样点、L 条含中点的测线、
R 个原峰，端部计 `8192+256S+512(EL+R)`。对 C 格、总面积 U、测线总长度 V、色域面数 F 和
半局部核长 H，原色域面数 F₀。所有格先付 `8192+(8192+64F₀)C+512U`，保留完整原色并复验
中位色。原线逐像素低于扫描背景下界、长度合格且通过画面纹理初检的格，按其总面积 U′ 和
测线总长 V′ 另付 `(32+32F)U′+(256+96F+64H)V′`，整批付清后再核验原线双尺度和整格
三套色域。初检失败不丢弃原像素，独立的扫描联合色域复核仍可读取。J 条连接共 Q 个像素另计
`8192+128Q+512J`。原 RGB 按每点 12 字节留存，附加保留上限分别为 `8192+1024L`、
`8192+2048C` 和 `8192+512J`。规划数组、色域、解码和逐格计算峰值在读取前一并核算。

两端扫描离开点和端格三区纹理均已取得时，`native_paired_terminal.py` 另核验扫描外沿是否被当作
照片边。只核验原登记暗带，内外两面要有相同的三区测线，且与片基供样带分开。外面和独立登记的
扫描边必须逐峰同向，所有对应峰都落在扫描离开包络中，原物理峰域要包含整个包络。若有多道符合的
暗带，该端保持未决。外面与扫描边可以来自同一过渡，两者只用来确认身份。

在各区最靠近扫描端的合格纹理格至 TIFF 端部之间，读完整测线横向范围及接面核，复核重叠的原测线、
中点和纹理格读数。原片基色域内须只有一条四连通分量横贯读区。对内面逐列投影完整位置、方向和
联合物理直线域，包括横向搜索半径与像素单元。仅取完全越过内面、仍在所有扫描离开包络以内的整像素，
同一片基分量仍须唯一贯通首末测线，每条原测线及中点都须有至少一个过渡核长的连续片基。扣去该分量，
三区整格须同属一个画面分量，全部扫描外沿峰和扫描背景须同属另一分量。内面全部原测线的原峰范围内
还须有接回同一片基与画面的双尺度逐通道有符号接点，接点须符合实测列的物理直线域。

通过的片基连接以端别、原带、内面和扫描边身份登记到同源照片分区。当前相位筛选和完整历史检查
共用 `native_paired_roles.py` 核对各自全部实际状态。仅当同一端格始终绑定同一条零位移扫描外沿、
原参考测线和联合线域不变且没有连接修正时，才能排除该解释。定向检查已退出的弱线时不消费此反证。
保留原始竞争记录与失败原因，不补照片边、不收窄保护、不推断另一个端点或照片宽度。

两条不同的扫描端线均已实测、每张照片在三区原测线上都有不同的原生画面格时，同一分区还可检验
内格的单侧直接锚点。每个实际变体须保留同一完整物理 W 域、同一原线和角色，另一边未绑定。
原边须有三区原峰，锚点无偏移、连接修正、重复绑定或相邻接触及重叠关系。按单侧原边平移 W 的
既有合同，比较原边参考位置与该照片整个连通分区的对侧极值。保留每个原峰按测线距离加半像素、
最大允许角度和实测斜率外推至参考线的完整并集，同时包括原边、保护区间、联合直线域及所有绑定
的完整坐标。能容纳的最大宽度加半局部核保护及 `1e-7 px` 后仍小于格式 W 下界，才排除该角色。
不使用拟合中心、拟合宽度或被直接锚点替代的 Grid 位置。端格、缺峰、相切和位置不明均保留。
此项不授予其他边坐标权限。原生纹理复用同次读数，不重复计为独立证据。入选方案继续通过原相位、
邻接、宽高、内容、裁切预算和整源安全检查。普通报告复核分区、关联身份和历史反证，黄金另从
原 TIFF 重建。报告 schema 为 330。

若登记边对形成全部片基分隔、分隔两侧均接回同色扫描背景，且至少一端留有超过最大步距的片带，
`native_separated_partition.py` 可独立建立上述内格宽度反证所需的画面身份。原分区须无未定归属、
无跨墙画面格，全部分区均能容纳最小宽度。用共同外缘颜色和原码值误差，在全部原测线及中点核实
两个不同的有符号扫描端，先预留过渡量。端格只采样相邻分隔以内一个最小宽度的部分，内格使用原分区。
沿每条原测线将范围八等分，各取最靠两端的完整内容格，两端同格时只读一次。同一片基供样的局部核原值必须逐点一致，
再核验原始片基色域、局部核及宽核横向中位色域、整格二维纹理和测线双尺度分离。每张均须有三区
不同原内容身份。沿片带顺序每格再选一处实测画面，相邻两个完整内容格的最近距离须严格大于
`W上界 + 2(原图横向长度 × tan(4°) + 半局部核) + 1e-7 px`。每步取可行格中结束最早者，
全部画面身份必须不同。端部余量、测量缺失和暗区不提供照片边、空格、截断、尺寸或输出权限。
原有端点核验、完整竞争集和保护范围保持。报告重建所有尝试和间隔，黄金从原 TIFF 重测。报告 schema 为 335。

**余片分区的已绑定边复核**（报告 schema 359）。原分区、画面身份和完整间距链成立后，内格
可用两道实测分隔间已核实的纹理复核原边。若全部原边共用短轴中线，再按三个区域分别由片尾反查
覆盖用户全部格数的序列。沿用原纹理检验，在完整内容格的中心列实测。两个相邻完整格之间的最近
距离必须严格超过上文 D。每步取合格格中起点最晚者。所有区域不得共用原内容身份，避开原序列和
各区已选身份，不重读原计划的格。追加读数按原测线数分批预付，复用每格成败。未完成序列不能
提供片端证据。

另可用同一条实测后续序列核对首格三区画面。对每个整格向外扩 `g+tan(4°)×该格至中线最远距离`，
从后往前取投影起点最晚的合格格，相邻投影的最近距离须严格大于 `W上界/cos(4°)+1e-7 px`。
三个首格都须独立接入该序列，各身份互异且不能复用上述三区序列。共同后续只计一次。
同序号读数若相隔超过 D，停用追加链。仅在已绑定边的原峰、保护、联合线域、偏移和所有模型
变体均与三区独立整格冲突时才反证。对外向端边，全部变体还须无邻接，整幅投影至内侧实测墙的
最大距离加保护仍须小于最小 W。原场景登记不变，追加纹理不参与同线判定或未绑定 Grid 的授权。

**余片端格与分隔的实测连接**（报告 schema 360）。仅在上述三区全序列及该端恒色余片均已核实后，
对相邻片基墙两侧分别检查。沿原带每条测线取第一次离开片基的有符号台阶，三个通道的共同区间
必须共同匹配唯一原边。两侧原峰须来自同一已完成的同格网查询，逐峰同极性、梯度和色调均达标，
色调差超过一个八位码。两边均须有三区直接支持，朝向端格的一边还须覆盖所有测线。
原角色标签不参与连接测量，测得连接也不补授角色。

连接起点沿照片方向越过共同台阶、原边全位置与保护区间、原峰定位区间，再留一个过渡间隔。
这只是采样位置，仍可能在某个原峰的物理不确定区内。三区各自的二维纹理锚必须越过全部原峰
物理区间和一个过渡间隔，距起点不少于宽核且不超过最小 W 的一半。沿锚点中列两侧各一个过渡
间隔回读原 RGB，穿过实测墙。重叠像素须与原墙完全一致，三条追加测线的首次三色接面和原测线
须共用同一直线，至起点不得重入片基。起点至锚点整条带逐像素离开片基与外域，中心列双尺度分离。
起点处取半局部核长的整带，沿两轴的每通道中位数极差均须超过一个八位码。三个区域都成立时，
该段作为连接到已测纹理的可见画面，仅供无邻接的内向已绑定边反证。它不单独算一份纹理或一条照片边。

对外向端边，只可补查三区端点中最靠内的一处，且不能超过另两区原有证据。复用已读的同一内容
身份、连续相接的两个完整格。每格均须有二维结构，所有像素均低于扫描外域上界，每格唯一贯通的
亮列带须至少有一个过渡间隔且容得下四列子格。两带分别通过二维纹理和整带颜色分离后，
接缝还须保留共同中列及两侧相邻列，三列各自连续通过双尺度分离。两格只登记一份画面，
以两个完整格的外包框参与严格排除。仍须满足外向端边的最小 W 反证。

保留全部原峰、保护范围、模型变体和失败读数。新读数只供上述完整绑定反证，不提供尺寸、无绑定边、
片夹或自动批准权限。复用原测线中位数和原格索引。每端两面逐线逐顶点预付共线裁剪，新增条带按
原像素总数、色域面数、测线长度与核宽预付，包含已活跃的格索引、条带和查询表。相接格按对在原
纹理预算内预付，不重读 TIFF。超过分隔余额时不新增反证。报告重放全部原值，黄金另从原 TIFF 复测。

本项预留原序号检查开销后才使用分隔余额。沿用前述 N、T、P、D、E 记号，规划计
`8192+256[N(2T+1)+16PT+D+E]` 次，暂存上界为 `16384+1024N+32768PT+4096F₀` 字节，
F₀ 为原始色域面数。宽核供样 M 行、共 A 点，另计 `8192+128M²+256A` 次，
保留 `8192+12A` 字节，暂存另加 `65536M+256A` 字节。扫描端和至多 16PT 个整格复用上述
原纹理逐项计费，整格单项预留覆盖分组、身份及顺序间隔复核。读数不足时不生成宽度反证。

**余片分区的尺寸和整幅可见范围**（报告 schema 361）。量出同一端的完整连接后，可另用原图核实
尺寸和覆盖范围。连接和切口本身不提供尺寸。全部原测线共同落在非截断片基色域的连续段，
至少长一个局部核，数量须为指定格数加一。每个内段须包住原分隔核心。先从远离余片的一端
指定两张完整照片。逐面从片基段中央寻找首次三色台阶，不跨越非片基格。每一面所有测线都须
成功，照片方向一个宽核内须在三区分别找到连续一个局部核离开片基色域。每面同时只允许一条
原生线域满足全部三色共同区间，核对原峰极性、三区支持、同次登记和原有分隔边对。取各通道
台阶的并集、原边全域、保护范围及原峰定位区间的外包。两张照片不得共用边或峰，分别按完整
实测宽度合同核验。不能把两份 W 的交集当作其它照片的实际宽度。

在上述两张照片中避开两端不确定范围、最大倾斜和宽核半径，按原短轴查询位置逐线读两侧。
核实连续扫描背景、有限过渡、连续片基和朝向照片的首次三色上升，局部及宽核定位须相交，
保护两者并集。应用原有双线拟合、缺测、三区、单侧实测一致性和 H 范围要求。按原图顺序保留
首份完整的 H，另一份若也完整须覆盖该区间。没有完整实测对时不提供高度。尺寸齐备后早期未投影
成员可在相同登记条件下用本人的原始绑定重算投影，保留原准入、原失败和全部历史成员。

余片侧另查独立片基。按格式 W 上界、最大倾斜和双侧半局部核，从端格三区连接按最远可能画面
确定复核范围。全测线共同片基段须连续覆盖至该范围之外。靠照片端越过一个过渡间隔，固定取
一个局部核，按原片基墙算法核验贯通和同色双外缘。三色台阶逐测线实测，三区须有相同极性的
原峰，缺测不超过原格网限额。只核对各峰与本测线的台阶，不合并为一条直线，不授予原角色。
完整保留额外墙及一个局部核和从中线到角点的最大倾斜，另包含所有台阶、原边、保护、峰定位及
物理域外扩半局部核。不得借用别格 W 截短端格。额外墙以外到复核范围的任何画面格均阻断。

从另一端逐列检查到上述最远范围，保留所有非扫描背景的短轴范围，另一端和短轴两侧各外扩本轴
过渡间隔。每道内部片基墙的整个核心同时计入相邻两格。保留全部实测宽度位置和画面证据。
若原占用格在最远可能画面以外，只有完全位于已证实的斜切口内才能单列。须从已确认的截断恒色区
沿每一列连续追到切口，保留紧邻的两个宽核。外核每列须有至少一个过渡间隔的三通道亮带，
内核中位色低于片基上界，两核各通道中位差大于一个八位码。相邻列落差小于局部核。横向两端
各一个宽核内的最小错位须超过最大照片倾斜位移加两个宽核和 `1e-7 px`。逐列核实整格都在切口
前一个宽核内。原占用清单不变，另存切口索引，不计作已保护照片纹理。其它未覆盖格一律阻断。

只处理短轴直接边对已经唯一、原登记及所有范围完整、仅局部细化未闭合的成员。本人完整 H 须在
独立 H 内。原投影、局部及最终模型的长轴范围均保留半局部核，连同整幅可见范围和原有
`mandatory_source_footprint` 取凸包，不裁短源外义务。各成员原窗口和重建窗口都须通过本身预算，
所有存活成员再核对同源、同向、尺寸、分区、每格原证据以及共同固定窗口，整源 Gate 不变。
普通报告重算各原投影、分隔与外缘交叠、扫描列、切口剖面和共同保护。黄金从原 TIFF 完整复测。

上述复核仅使用分隔及相位余额。原测线上四个校准面及一道末端响应按核宽、最大查找距离、
原峰和直线域顶点预付。高度按两个完整域内的全部测线、两端原像素、核宽和色域面数预付。
额外墙复用同一颜色索引及原测墙计费。逐列扫描长 L、横向 T、所有复核墙合计 A 点时，预付
`8192+16LT+128L+64A` 次访问，每列保存两端各一个 32 位深度，分块统计。切口复核 M 列、
长度 R、宽核 B、间隔 G、额外占用格 U 时预付 `8192+16MR+256MB+32GBM+64MU` 次访问，
保存整列平台起点和相邻两核原值。成员按格数、局部范围和切口格数预付，再沿用原凸包和共同
窗口的计费。余额不足保留已完成证据，未完成的检查不能获得输出资格。

若每道分隔均在同一侧接到同色扫描背景，另一侧至少两道片基直达 TIFF 边缘，其余可见的截断接面
符合逐通道过渡要求，`native_raster_strip_texture.py` 可在完整历史中核验画面。此路径只适用于
单侧外域、无窄背景、无另行登记的端部片基、无待定画面或跨墙画面格的原分区。须沿原 TIFF 一整条
长边逐像素确认同一背景色，按全宽末端计划在两端分别测到超过两个过渡核的连续同色区域及颜色变化，
两次读取重合的扫描边必须一致。各端退回一个过渡核。把截断接面的完整像素单元同时计入相邻两格，
每格可见范围须至少容纳格式最小 W，且不超过步距上限。

记 `d = TIFF 短轴长度 × tan(4°) + 半局部核`，`r = 格式最小 W − d`。只在各格范围 [a,b] 的
公共内区 (b−r,a+r) 取完整内容格。各原测线分别取最靠两端及中点的格，同格只读一次。复用片基原样、
局部核和宽核色域，逐像素核验整格纹理和同线双尺度分离。一个原内容身份只保留首次合格读数，每张
照片三个区域各须有独立画面。每对相邻照片须有两个完整内容格，其最近距离大于
`格式最大 W + 2d + 1e-7 px`。该条件只核验这对照片，分隔及三区证据对每张照片都不可少。

只有原整组竞争成员能用这些事实复核内格单侧锚点和已绑定边的完整包络。内格宽度核验保留原分区，
另并入全部截断接面，不收窄两端。分区不给退出的角色、扫描外沿、Grid、裁切位置或自动输出授权。
报告重放原图长边、端部、分隔、所有取样和历史成员，黄金另从原 TIFF 复测。报告 schema 为 339。
按长边长度 L、照片数 P 预留 `8192+64L+1024P` 次、`8192+44L+1024P` 字节峰值，保留
`8192+12L+1024P` 字节。原序号开销优先。两端沿用完整短轴保护的读数额度，沿用前述 N、T、P、D
记号的取样规划为 `8192+128N(T+2)+4096PT+256D` 次、`16384+1024N+32768PT+4096F₀` 字节。
供样和至多 3PT 个整格沿用原纹理计费。部分读数保留，不足以确认整条时不提供反证。

**片基直达扫描边缘时的分隔与画面复测**（报告 schema 346）

原供样有至少两条同向直接边、没有另行登记的端部片基、最小 H 含固定留边能覆盖短轴时，若常规
片基带数量与指定格数不符，可按原生边的极性安排复测。保留所有闭合带。带的同向端点须同时邻近
原生直线的完整位置区间和至少一个同号原峰，距离各不超过一个局部核。全部供样边都须在内，每条
边最多关联一带，恰有格数减一条带入选。过宽的带从该端按供样带实测长度定位读区，取样核心向两侧
各多读一个局部核，留出过渡核。暗带、原峰和借用长度都只用于定位，不能给照片定边或排除其它位置。

逐像素重建所有分隔。每一道片基都须直达同一侧 TIFF 边缘，另一侧接同色完整扫描背景，不得含
截断接面、窄背景或第二外域。沿用上述两端、整条外缘、画面清单、三区纹理和相邻照片间距要求。
缺区时从该区原内容格寻找画面。前一对间距不足则先看靠后格，否则先看靠前格。仍缺间距时分别从
两格外侧核验。每个原格最多探测一次，各轴在一个局部核内按半过渡核向下取整且至少一步取样。
新格与原格等大，完整落在公共内区和同一空间区，不能与已确认格重叠。原登记格须复核中位色。
积分图只剔除含片基或背景候选像素的格；其余仍须有二维纹理、逐像素三套色域分离和中心线双尺度
分离。保留失败和成功的原始邻域，新格有独立坐标身份，不参加原测线片基接面投票。任何一格缺证
则整套复测不提供序号。原保护与分区取并集，逐成员复核固定框，独立 W、H 及完整竞争要求不变。
报告从原始聚合、材料带、外侧归属和连接约束重建获准参与定位的边，用于重放首次投影、补宽和
共同尺寸。另留最初的直接边核实原峰，二者的数量可以不同。

闭合带 K 条、边 E 条、原峰 P 项、供样窗口 D 个，预留 `4096+64(K+1)(1+E+P)+32KD` 次，
保留 `4096+128K+64KE` 字节，暂存另加 `8192+128(E+K+P)` 字节。扩展核心按完整读区计费。
内容格、已确认读数与照片数之和 N，原测线 T 条，邻域调度预留 `8192+256N(1+T+bit_length(N))`
次、`16384+1024N` 字节。邻域 A 像素、候选位置上限 B、同格已证实画面 C 个，内容格高 h、
面积 S，预留 `8192+128A+64B(1+T+C)` 次，保留 `4096+12(A+h)` 字节，暂存另加 `128A`。
结构检查逐项预留 `4096+256S+64F₀` 次。通过后再按整格及中心线的完整开销预留，沿用整格临时量。
所有读数共享原片带总上限，优先保留原序号检查额度。

当这份原图分区已逐格确认画面、某个历史成员完成邻接传播后仍有整格两边都未绑定，可用该成员
自身完整照片边对先独立测 W，再按原位置和原生序号约束最多复核一次局部边。仅接受已有内在坐标
证据、唯一匹配且未被原投影退出的原生边。空缺格的每条新增边必须分别通过实测正间隔连接该侧
原先已绑定的邻格边。同一格的另一侧、同批新增的边或别处的已测分隔均不能替代这份证明。
保留全部旧绑定、原相位锚点、原分隔身份和先前反证，新增实测邻接后才重拟合。新投影不能再退出
任何绑定。重拟合后从原始物理范围独立重测 W，必须保留全部原测宽照片及其观测身份、原 W 区间
以及重拟合前后的身份匹配。任何一项不满足时继续核验原成员。局部位置变化后重新核验最终格点、
片夹、邻接、短轴支撑和输出资格，历史成员仍不宣告排列获选。

报告 schema 为 340。单成员额外工作预留原局部查找上界、一次候选投影、两轮登记事实及每个角色
64 次检查，原分组、测宽证据和准备访问另计。额外保留首次 W 证据和 `8192+3072R` 字节，R 为角色数。
临时量预留原分区索引、`16384+4096R+1024(N+S)` 字节及原局部查询、原始分组与测宽峰值，
N 为登记观察数，S 为分隔数。与片基带补边互斥，沿用原全集上限。

单条片带覆盖整张原图且上述分区完整时，正式流程可在 Gate 前核验全体历史成员。若成员已独立取得
长轴、原生角色、W、相邻关系及片夹准入，短轴仍缺直接角色、直接证据或长轴投影权限，可单独证明
整幅扫描短轴都在固定裁切内。该证明不选择任何 Cross 拟合，原竞争、局部成员搜索状态及未能建立
逐照片输入的记录保留。短轴只能用未变更的本成员物理 H，H 下界含固定留边和实际请求高度均须
覆盖完整扫描短轴。部分角色仍需孔径、长宽比冲突、Cross 超限、逐照片已登记竞争或预算失败时不适用。
已与格点约束对账的 W 仍须从完整原生边对单独得到同一区间。检查每对坐标本身独立于 W、无既有
观测的物理先验及完整成员身份。两端沿用原生测宽的 `1e-9 px` 数值一致性要求，格点收窄不可替代。
采用“首末测宽与整幅保护”时，独立宽度及原峰归属按该节复核，其余整幅覆盖要求相同。

各格原长轴保护不得超出扫描范围，必须依原方向逐格包含该格全部已核实的纹理单元。另加两端原图读数
和全部实测分区，截断接面同时加入左右两格。保留原始窗口、源外义务和各侧截断记录，重算覆盖整幅
短轴的窗口与全部预算，报告由原几何和原图重新核对。每个成员以原窗口、四条有序直线和全幅方案
建立不可变的 `RasterAxisProjection`。只投影一次，成员和独立资格各复核原位置身份、轴、逐格直线和
全部输出。报告从这些输入重新投影。按整幅短轴核验上界预留一次，另计每格 256 次、原保护多边形
每个顶点 16 次、每个纹理单元 32 次，额外临时和保留空间每格各 8192 字节。全体仍须独立合格，原共同尺寸证明仍须独立的
W、H，扫描短轴长度不能用作照片高度。最终窗口再次逐格覆盖实测范围、全部接面及原序号证据，
重核所有成员的预算、内容及整源 Gate。任何成员未决时均不交付该共同输出。
普通报告另核对逐照片输入评估、每条补边的原始邻边、全幅保护的实测纹理数量、测宽前后工作和
全部成员工作总和。共同高度须与本组分区独立测得的高度及观测身份一致。

**截断分隔下的独立照片高度及共同留边**（报告 schema 341）

上面的逐格分区完整成立后，复用原片基的像素、局部和宽核三套色域，在每个内格的公共内区核验
原登记短轴测线。须容纳整个宽核，且至少有 `2×最大缺步数+3` 条原测线。两端各读
`D = ceil(扫描短轴长度−物理最小 H)+宽核` 行，两区不得相交且各能容纳两个局部核。
扫描背景侧须实测同色背景到片基的双尺度过渡，另一侧须从 TIFF 真边开始读到片基。
只追踪首次连接的片基。取原列及以其为中心的完整横带，向画面内多读一个局部核。三种尺度
均须在同处读到片基和异于扫描背景的画面，片基段起止与原列偏差各不超过一个过渡核。短缺口须
有原像素连通证据，所有不确定行保留。每条测线的上下边各自测量，原供样和多尺度不重复计票。

按原光圈边线规则核验成对读数的三区多数和缺步数。若未通过且原缺对数恰为允许的最大缺步数，
只在全部相邻原测线的整数中点补一轮。合并全部读数后仍使用原缺步上限，拟合须包含未配对的
单边读数，保留原角度、过渡误差和物理 H 区间。所有内格检查结束，恰有一格合格且未缺预算，
才向共同尺寸证明提供这一对实测边和 H。它不提供单格 Cross 结论、照片顺序或扫描外边界。

以 N 条登记线、P 格预留 `8192+128NP` 次，保留 `8192+2048(P+2N)` 字节，另计
`8192+2048N` 字节临时量。每个 K 线内格预付两轮拟合 `4096+256(K²+(2K−1)²)` 次、
`8192+2048K` 字节。原列 F₀ 个色面预留 `4096+D(128+32F₀)` 次，保留 `4096+12D` 字节，
另用 `(192+16F₀)D` 字节。横带 R 行、S 像素，三种色面总数 F、单组最大值 M，过渡核 g、
局部核 L。横带预留 `8192+160S+32FR+128(2g+1)(L+F)` 次，保留 `4096+12S` 字节，另用
`96S+16FR` 字节。连通复核再预留 `(96+32F)S` 次和 `(96+16M)S` 字节，保留原序号核验额度。

全幅保护成员的共同 W 只用首次独立测量与最终实际绑定中同格、同边、同证据组和同宽度区间的
边对。靠 W 排除竞争后才成立的边不得反向测 W。每名此类成员按其原始测宽对数 A 和本组最大
格数 B 另计 `32A+16B` 次。共同窗口按每格所有保护区间的并集、原相邻照片归属和本格宽度，
重算真实源域内可用的起点范围。沿用共同窗口每格每成员
128 次线性开销。普通报告校验分组、共同开销下界、上述原始尺寸和窗口及逐成员实际预算；
开发验证另从原图重测。未决成员仍阻止自动出片。

**早期排列的首次原图核验**（报告 schema 342）

截断分隔已取得上述完整逐格分区时，早期记录可能生成于原测线登记之前。这些记录原本没有
做过直接边界资格投影。只有原输入残差、锚点权限、片夹和源域均通过，原作用域与当前作用域
的格式、方向、格数、原邻接、比例、片夹和相位限制完全一致，才允许补做一次。原输入须没有
原测线查询、标定 Grid 或接触和重叠观察，源域只允许增补同源登记的照片序号。两作用域均不得
超限或另有相位锚点上限。另有分隔中心或相位配对的输入不适用。已做过投影的成员不重试。

保留生产者的原始记录。用该成员的初始绑定和登记的原图事实独立计算，不能引用其他成员的
投影、局部绑定、裁切或 W。先核验已有锚点、原始分隔和 Grid 重叠反证，检查原格序、整数偏移、
残差和实测邻接，再从保留的锚点重建相位证据。首次投影失败时保留失败和原始输入，仍需独立
物理反证才可排除。局部补边、后续邻接拟合、被退出边的原观测和同格宽度检查都包含这一步的
结果。后续边界可使用另一条有独立资格的观测。补宽时不能恢复同位置已退出的同一观测。

记 R 为角色数，N 为原生边、分隔、接触和重叠观察总数，Q 为查询数，T 为每次查询的测线数，
C 为 `(R/2)(1+T)(1+Q)`。每个符合前提的成员在求解前另付一次固定成员投影上限及
`4096+8R(N+R)+32C` 次。首次投影的临时反证只用恰有一面未绑定的邻接，成功后按
`(1+单面未绑定的邻接数)(1+T)(1+Q)` 结算 C，含一次准备。正式连续性仍检查全部邻接。
原输入没有邻接、所有 F 份直接角色事实均不可用且未保护争议边对时，登记无锚点，
不求解、不查邻接，按 `4096+8(R²+FN)` 结算。临时空间 `16384+2048R+1024N+256R(1+T)(1+Q)` 字节，另保留
`8192+3072R` 字节。原证据分组另按实际登记，直接拟合和 Grid 求解合计至多一次。
普通报告复核原成员、当前测量来源、退出边、求解记录和费用。开发验证另从输入重新计算。

长片头后的两组独立纹理已确认全片顺序时，早期记录也可能缺少首次 Grid 求解。须通过上述
作用域和准入核验，至少有一格两侧全缺、其余绑定均为原相位锚点，且未取得 W 推导、邻接或
Grid 状态。同序号原分隔须具备同源全幅正间距。本成员原锚点须绑定这道分隔两面，或绑定
该分隔与相邻分隔相向的两面，构成完整内格。只在局部补边前独立重算原映射，不得取用后期
排列的投影、W 或裁切结果。按唯一身份索引分隔，临时预留 `4096+128×分隔数` 字节。每个未投影
作用域的成员另付 `32(1+作用域数+分隔数+3×格数)` 次调度检查，求解、报告和失败沿用上述合同。

**局部补边前复查不可改绑的原边**（报告 schema 383）。双链或交错测线已经核实全片顺序，
同一分区不依赖保留片头、单面接触或画面纹理角色反证时，`template_strip_completion.py` 可
提前检查登记原边与本格分区的冲突。原绑定必须是三区直接实测、明确支持本角色的相位锚点。
原始与已求得的首次投影绑定完全相同，原线、拟合区间、全位置、方向、基准测线和中心坐标均须
与登记一致。不接受连接线、位置偏移、补回的原角色或另行构造的边对。局部补边只填空位，
后续投影不能按缺证移除该锚点。

中心在分区外仅用于调度。沿用逐测线原峰、完整物理线和保护区间的联合外包，须与加过渡保护的
同序号原分区严格分离。反证成立时保留该成员、原始准入与冲突证据，省去后续重拟合。其余情况
继续原全量核验。普通报告从登记原边、原测线、原绑定和首次投影重算冲突与费用，不接受未付费
的提前排除。此项不提供尺寸、定位或输出资格。

R 为角色数，检查计划计 `64+16R` 次，临时空间 `16384+1024R` 字节。首次使用原边索引另计
两倍原边数，沿用共享准备的查询、构造和保留空间。对中心在分区外的每条原锚点，物理线顶点数
V、过渡数 P，计 `32+8(V+P)` 次。通过绑定核对后，每条原峰测线按原规则计
`12×(2+所查绑定版本数)` 次。单步额度不足时停止提前检查。

**从分隔两面恢复内格**（报告 schema 382）。长片头分区的两条画面链都完整，原成员已完成
邻接传播且尚未推导宽度时，允许一次局部复查。若无绑定被投影移出，须只有一个内格缺边，
两邻格各自朝向内格的边均已绑定，内格可缺一边或两边。若有移出，须已编译 Grid，恰有一项
移出且已由原图分区独立反证。原角色当前绑定该分隔的另一面。反证只排除原角色，不授权反向
使用。此时内格两侧全缺，连同邻格共缺三边。两种情况都须同时找到左右两道分隔的四条不同
原边，已绑定的每一面都须保持同一身份。
邻格各自的另一端须已绑定相邻分隔的同序号原边。三格范围不得含未归属格，其他位置的未归属
内容仍保留。每条补边按实际极性、原物理线、原局部搜索半径、完整位置域相交和分区复核。
逐格重核物理宽度相容性，原绑定保持，新增位置取完整外包且只作局部边。

两道分隔都须由原连续性测量登记为严格正间距。保留原关系和锚点，重算本成员后不得再移出
任何绑定，全部原生角色须获支持。两区边的上下边界条件继续有效。报告保留两道分隔身份、
新增角色、原始与重新计算的绑定及费用。单道分隔补边与本次复查互斥。两者均不代替原 W、H、
Cross、全体成员保护、共同窗口和整源判断。缺少独立尺寸或全幅保护时结果只进入开发诊断。

设角色数 R、原边数 N、分隔数 B、未归属格数 U、原测线数 T、单次注册事实费用 F。计划检查
计 `1024+64(R+B+U)` 次，继续时另计 `2F+16(N+2B)+3(32+80T)` 次及一次原投影上界。
按原单分隔复查预留分区空间外加 `16384+2048R+1024(N+B)` 字节，保留 `8192+3072R` 字节。

**同一分隔保留不同的原生末边**（报告 schema 384）。正向长片头分区有两条完整画面链时，
`template_strip_end.py` 在原图侧按有序分隔各核验一次。暗带左侧的两份直接测量须为同组仅有
的两条 END，原绑定的峰集严格包含于登记末边峰集。右侧 START 无原峰别名。三者均须有明确
原角色、三区独立支持、同一基准和完整物理线。各原峰来自同一完成查询，逐一对应原极性、
测线和完整位置。带中峰集须恰为登记末边全部原峰及同线起边原峰，带本身支持暗片基且有正间距。
不接受反向、第二条配对带或借用联合间距收窄。连同未配对原峰在内，两边全测线外包严格分离。
原峰外包只查先后次序。参考线间距取两份末边与起边的完整区间、保护区间及原登记间距的外包。

只有内格两边全缺、上一格末边已有独立原绑定时，才可在上述双分隔复查中使用这项证据。补边后
本成员两侧直接绑定均须有三区权限、零偏移、无连接，且保留全部绑定误差。原查询完整覆盖邻接，
同一序号无直接配对带、接触、重叠或材料反证时，才在邻接核验中使用登记间距。保留不同末边
各自的绑定、坐标、原误差和同一材料身份。补边投影、最终相位与邻接再次核对两面。证据不供
相位、独立票数、全高分离或新尺寸。原生边、带、测量集、有序墙总数加一为 N，原峰总数 P，
T 为分区测线数、两份末边峰数之和与材料峰数的最大值。预检计 `4096+64N` 次及 `8192+512N`
字节。每道需要核对的墙另计 `1024+32×(原生边数+带数+测量集数)+256T+4P` 次，
峰值 `16384+1024N+2048T` 字节，保留 1024 字节。成员沿用补边预检及原登记事实费用。

**首格画面延续与退出末边**（报告 schema 384）。上述分区存在第一道分隔前的两区原生末边时，
`native_first_strip_scene.py` 在首格三区分别取探测带前最靠后的已确认内容格。父身份各异，
从最早内容格向前一个宽核到探测带前，横向取首末测线各加半宽核，限原墙未修补区域。排除
原墙及其后像素。逐像素沿用原片基上界、扫描背景下界和四连通画面检查，三个整格须在同一
分量内。腐蚀一圈后，所有原测线和基准线两侧的整数列均须在读区倒数第二行结束连续一个局部核，
该行在每线两侧各一个过渡步距内也须连续。只取这行像素的近沿证明画面至少延伸至此。

仅对已由原投影移出的首格 END，检查所有仍带该绑定的原版本。原峰、完整位置与保护、原物理
线和绑定在全部原峰测线外沿间的投影、各版本参考线模型均须早于上述画面近沿两个局部半核以上。
只解除这条已退出末边的义务，保留原成员。若该成员另有内格缺双边，首格原起边和第二格原起边
都在、后者精确绑定第一道分隔时，可同时补首格末边。首格已有末边须与该带一致，不能替换。
首道与内格两侧的实测正间距都须在本成员成立，仍最多补三条边、重投影一次。报告重放原像素、
分隔原峰、退出反证、重新测得的邻接与费用。

令 T 为原测线数，N 为确认内容格、片基样本和墙数之和加原边数乘 `1+T`，A 为读区像素数。
预检计 `8192+128N` 次及 `16384+256N` 字节，实际读取计 `8192+224A` 次，保留
`4096+12A` 字节，临时另用 `16384+96A` 字节。每条退出边有 V 个物理顶点、P 个原峰、M 份
仍含原绑定的版本时，另计 `1024+64(M+1)(1+V+T+P)` 次。

**从有序内格独立测高**（报告 schema 382）。正向分区的原分隔与两条画面链均已成立时，
`native_strip_rim.py` 在两道分隔之间核验照片高度。以最小 W 扣除全倾角和宽核半径，取任何
合法位置都在同一格内的原登记测线，至少六条。两端都须成对支持，原测线上下两侧各自至多
缺一步。未达要求的格在首个确定失败处停读。其余格补读所有互不重叠的宽核，合并后三区
各须成对过半且至少两对，相邻成对间距不超过原步距。拟合保留所有单侧读数及原间隔误差，
在两端投影完整物理线域。整个高度范围须落入先验。多格成立时，后续每格须容纳首格完整
区间。计费失败不供高。原读数、单边失败和测量身份保存在 `strip_rim`。此项只供共同 H，
不裁剪原保护区，也不提供单格短轴、片夹或批准权限。

每线从源边向内，先用中心列首次离开全分隔扫描背景色域的位置调度读区，再对局部、宽核
分别逐像素核验扫描背景前缀。按过渡步距 g 合并原色中位数。第一段片基须在两个宽核内
开始，保留扫描边缘过渡的原限制，两个尺度的连续片基须共同覆盖一个局部核。首个离开片基的
位置至多两步内须进入连续两个局部核的画面。各通道均须有超过一个原色量级的上升，逐步
至少一个通道上升超过该量级，不得反转超过该量级或回到片基。整段画面须与片基色域分离，
各通道最小值高于最近片基核的最大值，最大值低于该线上最后一段完整扫描背景核的最小值，
两差均超过一个原色量级。两尺度过渡区间须相交，取完整外包。

分隔数 D，原测线数 T，单格可放的独立宽核数上限 N。计划按 `8192+256D(1+T)` 次、
`16384+1024D(1+T)` 字节，逐格另计 `8192+256N²` 次、`16384+2048N` 字节，保留 4096 字节。
每侧中心列深度 R 沿用内格先验读深，计 `4096+64R` 次。局部核 L、宽核 B、实际读区 P 像素、
片基面数 F、`K=⌈L/g⌉+⌈(3B+2g)/g⌉`，读区至中心列首次离开后 `3B+3g` 行，最远 R。
预留 `8192+64P+320Kg(2⌊(B−1)/2⌋+1)+K(512+128F)` 次。两步分别保留 `4096+12R`、
`4096+12P` 字节，临时量分别另加 `128R`、`32768+192P+128KF` 字节。

**交错测线上的片基与画面接点**（报告 schema 386）。在单一原片基供样、交错测线及两条独立
画面链成立时，复用纹理测量的局部核与宽核片基色域。每个尺度仍从同线完整扫描背景前缀和
第一段连续原片基开始，沿用上述过渡检查。在相应尺度首次连续两步离开色域超过一个原码时，
前一格须在一个原码内，之前一个局部核的三色中位数须在色域内。之后两个局部核全程不返回
色域，第一个宽核每步以及两个局部核各自的三色中位数均须离开超过一个原码。至少一个相同
通道在两个尺度整段高于片基一个原码以上。各核按步距向上取整。

画面所有通道须比同线背景低一个原码以上。若仅一个通道触及此限，其余通道仍须全部分离。
在每个触及的读数，该通道须高于同一上升通道，超过原片基两通道差的非负上界两个原码以上，
同线背景的通道次序须以超过两个原码的差距全程相反。两尺度沿用接点相交和片基共同覆盖检查。
同一条线有原三通道接点时，两者必须相交且共同片基长至少一个局部核。取完整外包，相斥时
整条不供高。保留原、新接点、通道及冲突，合为同源一次测量。

两条画面链只证实顺序。交错读数具有逐格三区独立纹理时，内格单侧持续锚点须在每一原峰
测线上均容不下最小 W，另一侧在全幅最大倾斜、全部模型和原测量外包下仍越过实测分区两倍
局部半核，方可反证。保留接触、重叠及相邻义务，不能据此补边。片头另从第一道墙之前最靠近
照片、全测线共同覆盖宽核的片基段读取末两个过渡步距。整段须在唯一四连通片基上双侧接通
扫描外缘。所有原测线和中央列须在原分量中共同贯通至少一个步距，两链与首格全部已确认纹理
须在墙内侧。只对首格末边持续绑定且起边未绑定的完整照片，以墙最外界、全部原峰在各自测线
及最大倾斜下的基准线外包、所有模型逐一检验最小 W 与过渡保护。不得用此墙删去片头内容、
缩小保护区或更改用户指定格数。

末格内侧须有原分隔全测线三通道接面。长短轴物理核一致时，按内侧完整外包、最小 W 和
三个宽核加三步的余量限定从源末端向内的读深。每条原测线都须从连续背景穿过片基到达双尺度
有向接点，至少两个同名通道上升，不接受亮部例外。所有线须共享一个局部核的连续片基。
两侧各保留一步误差拟合联合直线，保留两端投影和各线接点。两面完整宽度区间须在物理先验内。
复核两接点之间所有步距的两尺度中位数，须全程离开片基色域、黑色和该线外侧宽核的扫描背景
一个原码以上。贯通线及三通道线各自须总数过半且三区各至少两条。末边反证仅检查持续绑定
且无邻接特例的原锚点。三通道且贯通的原峰线须过半、至少两个空间区。沿用同侧接面反证，
包括未贯通线在内的所有原峰、原物理线及各版本仍须与独立末边严格分离。两端的上述证据
仅供反证，单独不授予共同 W、短轴覆盖或出片权限。

额外两色域共 F 面，保留 `4096+256F` 字节和 4096 次访问。每条双尺度线在原读数之外增加
`8192+128(K+3)(F+16)` 次访问，4096 字节保留及 `128KF` 字节临时量。片头原曲线 J 个十六进制
字符、墙前共 N 步、原片基 P 面、纹理 R 格，读计划付 `16384+8J+64N(P+8)+128R` 次、
`32768+4J+128N(P+4)+256R` 字节，保留 8192 字节，原图按原墙读取、分类和连接计费。
片尾 T 条线、D 道墙、内面 V 个顶点，计划付 `A=16384+512(T²+D+V)` 次、2A 字节，保留 A。
两面之间所有测线共 N 步、双核共 S 个读点、背景各宽核上界 Q 像素，付
`16384+96S+N(1024+64F)+128TQ` 次，保留 `16384+48N+2048T` 字节，另付
`65536+128S+128N(F+8)` 字节。内格沿用整条原测线反证费用，片头另按两倍同类计划预付。
全部纳入原分区和历史全集额度，普通报告重放，开发验证复测原 TIFF。

**同一道分隔的缺区原峰**（报告 schema 387）。交错测线已有两条独立画面链，且原双核接面
只确认分隔的一侧时，`native_strip_binding.py` 可复用两种核各自的片基色域核实另一侧。
每条原测线上，两个尺度共同的唯一连续片基段须在原段内，至少长一个局部核，且同一整步
在未经补接的原分量中通过两种核的覆盖检查。两尺度首次离开的距离相差至多一步，此后一个
宽核不得回到片基。所有测线在两个尺度上至少有两个相同通道保持原有向响应，三区各有
三通道测线。若原色域同线两核也有一致双通道接面，逐核位置差均不得超过一步。

两面在每条线上严格有序，各自只允许一条同极性原物理线与全部宽核接点相容。两条边须唯一
对应同一条有正间距的实测暗带。待补边须为原二区直接测量。以每条线的接点两端各扩局部
半核检查所有同格网完整查询，定位区间相交的峰必须唯一、峰心在内，与原边同查询、同方向，
梯度和色调均达标，保留全部旧峰。缺区至少另有两条三通道测线带有尚未用于任何边的原峰。
所有峰的物理区间、全宽核接点须同时与同一原直线域相容。报告在 `strip_departures.bindings`
保留原边、对面、暗带、接点、通道和新增峰。只为本序号与本原边提供归属，沿用原误差。
不进入用于反证的 `faces`，不单独供尺寸或自动批准。普通报告重放，黄金验证复测原图。

T 条线、M 份原查询、E 条原边，计划付 `4096+128(E+M)` 次、原临时量加 8192 字节。
记 P 为各查询测线数 T 加峰数之和，Q 为一加暗带数、边数和各边峰数之和，V 为原线顶点总数，
F 为两个色域的总面数，D 为计划分隔数，N 为双核总步数，S 为宽核总像素数。
令 `C=4T(V+(4T+1)E)+12T(V+12T+1)`，预付
`16384+64S+N(1024+48F)+128P+D(8192T²+128(Q+P)+64C)` 次。
保留 `8192+D(4096+2048T)` 字节，峰值另含原临时量及 `128N(8+F)+1024(Q+V+T)+256P`
字节。额度不足保留原接面，整批不补归属。

**扫描背景贯通片头时的整幅保护**（报告 schema 388）。正向片带有两条独立的交错画面链、
每格有已确认纹理，内格实测高度、首格前的独立片基屏障和末格双面有向接点均已成立时，
`native_exterior_strip.py` 核查首格分区中落在屏障外的原内容格。把这些格的长轴外包两端各
加一宽核，读取全高，连同全幅最大倾斜和一个过渡步距 g，到屏障仍不足最小 W。按所有分隔
外侧的共同扫描背景范围逐像素分类。必须有唯一四连通分量从扫描一侧贯通另一侧，沿长轴
取整段局部核的交集、另沿两个方向取 g×g 整块交集后，各自仍须唯一贯通。边缘只检查源内
像素。每个外侧格的全部像素须属于原分量，格内每条长轴线都要接触两种收缩后贯通分量的
交集。外侧格单独保留索引，不提供照片支撑。全部已确认纹理必须在屏障内侧。

从屏障外全幅最大倾斜加一个宽核处开始，沿用下述整幅双侧扫描。最后一个完整单元必须
包住实测末边的全部测线与两端斜线投影。末段逐列全高检查三色极值，最后一个非背景像素
须在一个单元内，此后至少一局部核为连续背景。读取两侧全部列的背景前缀直到这个像素后
再加 g。以最浅的贯通接面和前缀向外留 g，保留之间全高。长轴保留首格屏障至最后一个
非背景像素及每格原分区的完整范围，各面再留 g。触及分隔的格默认两侧都保护。只有左右
各有原格、各自只接触一个开放分区，两侧格间各退 g 后仍有至少一宽核，并且其中有唯一
从一侧扫描外缘贯通至另一侧的原分隔分量，才可各归其侧。此时每份排列还须有同序号实测
正间距，原边对横跨该分隔。原分区、双侧义务、实测分离结果和未归属格均留账。

外包上下边对已有唯一解而上下线成员搜索超限时，保留搜索超限记录。局部精化须闭合，
无条件成员、额外竞争对、否决或宽高比冲突，原 W、H 不变。每份排列的外包、纵向投影、
已绑定角色及 W 各自合格，首格起边具有原密集连接且原读区覆盖屏障。末格前的每格
均有实测起边，首格和末格之前一格均有实测末边。所有原绑定（含退出的末边）的物理线
和统计方向在全高投影，退出的末边须与实测片尾相合。首格密集连接沿用原输出规则，
保留全部原始行的区间、完整统计拟合与原物理线族。不得借此撤销旧保护多边形。用本成员
完整原投影与上述范围的凸包复算固定窗口、采样和余量。各作用域及全部存活成员另行证明
共同 W、H 和共同窗口，核实全部原格、两链及逐格已确认纹理，执行整源 Gate。选中方案的
报告摘要与实际外包用途一致，每格各成员保留自身权限标识。原报告重放，开发验证复测原图。

沿用原分区、历史全集和扫描额度。原格、确认纹理及 D 道分隔合计 N 项，规划预付
`16384+512N(1+D)` 次，`32768+2048N` 字节。片头背景 A 像素、贯通两侧的全计划共 R 个
采样位置、局部核 L、末段 T 列、全高 H、源长 S、两侧前缀 P 像素、原分隔共 B 像素。
四阶段分别预付 `16384` 加 `160A`、`(256+4L)R`、`32TH`、`16P+128B+64S` 次访问；
各保留 `16384` 加 `A+2048N`、`12R`、`24T`、`P+64S` 字节，峰值分别另加
`65536+96A`、原贯通计划临时量加 `80R`、`65536+128T`、原计划临时量加 `64S+64B` 字节。
每成员另付 `8192+512×角色数+256×历次绑定数+64×顶点数+16×密集行数+64×上下线作用域数`
次，原窗口、保留量、共同尺寸和位置逐项计费。读区不完整或超限时不授予整幅保护。

**长片头后的整幅保护**（报告 schema 385）。两条独立画面链、每一道有向分隔和共同实测高度
均已成立时，`native_strip_scan.py` 可从不透光片头量到最后一处离开扫描背景的像素。沿用
片基供样、测线、方向、局部核 L、宽核 B 和过渡步距 g。先用第一段足长的同通道亮线确定
分隔与扫描边缘的连接，继续逐列检查同一通道、相邻亮线区间相交及另一侧接面。首次失败即停。
两端分别只读到原连通片基的首个像素再加最大核，覆盖亮线、原色过渡与全部对比窗口。
不延伸未检列。用实际连接重算整幅分区，保留所有未归属内容格。

片头内距已确认黑区末端 L 的完整宽核须上下均有两个尺度的有向接面，黑区逐列贯通。
从原黑区末端再读三个宽核，逐行查第一处非零响应，邻行幅度至多 g，每行都在唯一原生起边
的物理线域内。留出 g 后，整宽核所有通道均须持续离开黑色。另一端从最后一个完整扫描边缘
单元起，查全部原测线和末段逐列全高三色极值。每线离开背景的位置须在独立末边内，向画面内
留出 g 后有完整宽核与黑色、扫描背景分离。最后一处非背景须在末段第一单元内，之后有至少
L 列全高连续背景。保留从实测黑带到最后一处非背景的全部像素范围，两端和每格分区再向外加 g。

短轴两侧以 2B 为一单元，在四等分处取三个原样本的中位数。沿用原双核有向响应，要求同一
分量经过所有分隔并贯通从黑带到末段的每个单元。逐列逐像素从扫描真边核对所有分隔共同的
背景色域，最多检查到各面已证前缀的最小深度。将各侧全部前缀与贯通分量最浅接点取较小者，
再退 g。保留之间的全高，不按候选上下线缩减。原胶片上一处内格已有独立测高时，可从其全部
接面（含单边）重建两套物理线域。把本格范围向外扩整幅最大倾斜与 g，取所有可行线共同保证的
内部范围。部分高度的边须和同格同侧角色、邻接另一面、登记原峰及全部测线对应。原峰与拟合
投影都在上述长轴区间内且每条测线含半像素均在保证范围内，才可证明该角色。原峰用于核对
接面，不取代实测分区、原保护范围或实际物理线。相同接面用于测高和查归属只算同源证据。

`template_strip_output.py` 只接受本成员所有边都已直接绑定、每道正间距对应原分隔、首尾同源、
W 已由完整格独立取得的正向排列。两个不同的直接上下边对仍保留原未决结论，局部精化须闭合，
不得有另行登记的外包成员、否决或宽高比冲突。登记搜索不能列全上下线时，实测全域独立覆盖
任何上下位置能改变的可见画面，不能把搜索改为成功。两份原投影均用本成员原 W、H 重算并
通过各自余量和采样域核验。保留首份完整保护多边形，合并另一份完整外包、实测分区和实际绑定
全部历史版本的边际与联合斜线投影。被原图反证移出的旧角色独立留账。早期未绑定的预测不能
替换真实端边。不得剪掉源外义务。原片夹、源域、Grid、邻接、全部存活成员资格及各作用域共同
尺寸与固定窗口均须通过。逐格复核两条画面链、原内容格和全部纹理格。未归属格须被每个可能
归属的窗口保护，不计作额外证人。仍须完整内容检查和整源 Gate。

仅当原逐格共同 H 限于首选人工复核、权限不可用且未通过预算，独立全片证明才可与它并存。
两份方案身份、尺寸、预算和来源分别核验，均占保留额度。黄金报告用 `common_height_review`
保留旧方案，用 `common_output` 记录完整竞争的输出，均不取用单个成员的排序特征。
普通报告重建原始读数、历史绑定、两份投影及窗口。开发校验另从原 TIFF 复测。

分隔有 N 列、T 行，两端读深之和 D。亮线计划预付 `4096+8NT` 次和 `8192+4NT+64N` 字节，
实读按 `8192+512ND` 次和 `16384+128ND` 字节。扫描轨实查 S 个位置，全长格网有 A 个位置，
原边数 E、测线数 R、内格数 F、合格格全部测高线数 K、墙数 M，预付
`16384+(224+4L)S+32A+128(E(R+1)F+K²+M)` 次。末段 C 列、末端原线共 P 点、片头物理线 V 顶点，
预付 `16384+16CT+128P+224BT+256T+32TV` 次。全长 X 列、前缀实际读区 U 点，按
`8192+(长轴为 X 时 10，否则 16)U+64X+512M` 次。分别预留轨道图、两端原色及压缩前缀和重放
暂存空间，先预付再测量。各成员另按角色数 J、历史实际绑定数 Q、顶点总数 Z、上下边作用域数 G、
已核对的局部原边数 P₁ 收取 `4096+256J+48Q+8Z+32G+32P₁` 次，含次选完整投影和原预算，
另计原共同保护与输出费用。重投影暂存 `65536+32768×格数` 字节，保留历史区间和次选保护
`4096+1024×格数+128×次选顶点数` 字节。最终序号检查按全部历史每份 256 次、每份存活成员
`512×(1+格数)` 次、原证人每个 128 次、确认纹理格每个 32 次、未归属每项每格 128 次，另计
原窗口与逐格余量检查。预算不足不取得出片权限。

**首末格的连续片基和独立测高**（报告 schema 347）

有向分隔与全条画面分区成立后，先完成全部内格测高和片基侧面检查。内格均未取得高度且没有
测线因预算缺失时，可核验首末格。每端的确定内区须有至少六条容纳整个宽核的原登记测线。
沿扫描真边取深度为三个局部核的原色带，核对与原分隔重叠的每个像素。前一个局部核内，三组
片基色域共同接受的原像素须有同一八连通分量，从分隔全部起始列连续覆盖到最远测线。隔开的
同色斑点不能证明接面。保留原测线，并以半个局部核向下取整、最小一步，在其间增测。

记过渡核为 g，局部核为 L。近侧从首行起的共同片基长度须在 [2g, 2L]，原列须从首行连到
末段 g 行内，至少覆盖 2g 行并有连续 g 行。三种读数均须核对整个片基段、在 g 行内离开色域、
通过 g 和 2g 的有向色差检查，之后完整 L 行不得重新进入共同片基，画面须与扫描背景可区分。
对侧仍用原多尺度边界测量。成对点距两端原测线各不超过 L，相邻成对点按距离除以最大原步距
向上取整再减一累计缺步，仍受原缺步上限约束。三区各至少有两组宽核互不重叠的成对点。
拟合保留全部单边读数、原倾角和物理高度限制。两端均完整核验且恰有一端合格，才以该端两条
独立观测提供共同 H。它不提供格序、单格 Cross 或片夹资格。报告重放原分隔、色带和全部读数。

登记 T 条测线预付 `8192+512T` 次和 `16384+4096T` 字节，其中保留 `8192+256T` 字节。
每端色带 P 个像素，Q=P/3，三组色面总数 F、单组最大 M，预付 `8192+64P+(96+32F)Q` 次，
保留 `8192+12P` 字节，临时量 A 为 `8192+64P+(96+16M)Q` 字节。连通后按去重前的原测线和
增测线之和 N、深度 d=3L、宽核半径 r，另付
`8192+256N²+N(8192+160d(2r+1)+32Fd+128(2g+1)(L+F))` 次，保留 `8192+N(4096+12d)`
字节，临时量为 `A+2048N` 字节。对侧逐列另按原合同计费。

若最后一次带邻接和锚点上限的求解未超限、未投影且没有成员，可在同源完整分区中找回
唯一已登记的原测量作用域。两者须有完全相同的模板、片夹、原输入与含序号的源域，均无另定
相位、分隔中心和相位配对。原测量作用域须有成员、已投影且未超限，无邻接或锚点上限。
只取原测量上下文，沿用上节所有首次投影条件，再逐项核对本次原图输入。早期成员以自己的
绑定独立计算。保留后续作用域、上限和全部竞争记录，不复制其他成员的投影或资格。
S 个作用域、P 格、N 个测线查询及接触、重叠、分隔相位和中心标识，查找一次计
`1024+S(256+16N+64P)` 次。普通报告复核来源、投影和工作量，开发验证另从原图重算。

**首次标定和实测锚点的联合范围**（报告 schema 348）

有一个完整格两边都未绑定，且早期测量尚无校准 Grid 时，原拟合的残差超限仍保留在账。
只有新登记了同模板的有效校准、原绑定全部为直接相位锚点且至少一条、没有既有邻接、外部
相位、推导宽度或已求解的 Grid，才可在同一原图分区补做首次标定。仍须通过上文的同源、
片夹、源域和角色资格检查。首次投影按输入重新计算残差。原先不合格的几何必须由本成员
独立求出一次新 Grid，复核全部原始角色、偏移和投影后残差，不能原样采用。原材料争议另按下节
核验。沿用首次投影上限和角色扫描，报告复算投影身份、求解次数及残差。

校准 Grid 将每个实测锚点的完整输入区间作为该角色的线性约束。回算各角色边际时，在原角色
遍历内再次与同一约束求交，避免把同一过片距离在推回片头和推到原处时取成不同值。每个锚点
至多一次区间求交，沿用原线性投影预算。未绑定角色仍保留原传播范围。直接位置、完整原生
保护和方向域仍分别保留，不使用实测中心收缩物理区间。

**同一测线的照片宽度与完整分区**（报告 schema 349）

全幅片基分区已确定全部照片、没有共用接面时，`native_paired_roles.py` 可复核内格唯一直接
锚点与未绑定对边。所有阶段须同序、同向、同一锚点且没有邻接关系。三个空间区域均有支持，
锚点参考线在扫描中央。先用原边、有效区间、保护区间、直接绑定、物理线域和各阶段模型的
完整参考线范围，对照整格最宽外界。再逐条核对原峰与同一测线的远侧片基边，物理线域必须
落在相应原峰内。两项检查都须在计入过渡保护和 `1e-7` 后仍容不下最小照片宽度，
才能反证该排列。缺少原峰、任一测线仍放得下或同片宽度允许更小值，都保留解释。
直接边预检通过后，T 条分区测线、V 份阶段记录、N 个原峰、K 个线域顶点、M 格另付
`64(T+V(1+M)+N(4+K))` 次访问。证明保留 `4096+512N` 字节。

新增实测正间隙后，`template_phase_output.py` 在原格序上核对完整分区。各格须使用相同的
严格递增原测线。全格范围、原照片范围与逐测线范围的外包须互相分离，完整直接边须落在
对应范围内。首末外侧保留相位、最大步距、累计偏移和宽度允许的所有源外位置。接触、重叠、
已有光学限制或缺测均不增加本项限制。原邻接重拟合保留全部线性约束，满秩时在可行域内
最小化最大锚点残差来选代表位置。残差变量只供选点，所有范围仍从完整可行域投影。
R 个角色、各格共 S 条测线另预付 `512+64R+8S+4R(R+4)`，含一次代表位置求解。

只有全幅保护路径可用同一分区限制推算的对边。直接边与对边共用参考线、直接边两个极值和
推算位置都保留时，才将同片宽度与该格范围联合投影。平移线在原测线以外按完整斜率上界
延伸到角点。原生直接边、未平移的线、全格原图保护和首尾截断均单独保留。报告按原始输入
重建分区、逐峰反证、费用和各格保护。仍须逐成员独立取得资格，并通过整组共同窗口检查。

**相邻两格内的材料争议**（报告 schema 345）

全幅栅格分区下，`template_material_pair.py` 只处理相邻两张内格。初拟合残差超限、当前投影因一条边的
材料冲突失败，或更早作用域对自己的相同类型输入复测出该冲突时，保留原成员、原始失败及反证。
片夹与源域原本须准入，不得含既有邻接、锚点上限、相位或过片定位来源。已失败的坐标投影不重试。
亮带的两条原生线必须落在同格、同侧，另一条独立暗带跨过实测分隔且有至少两区支持。两格及其外侧
不能有未分开的截断接面。两格均须保留完整原图分区，所有相关原生线的全幅位置、方向、联合线域、
各自原峰和已绑定模型区间含半像素均须在所属格内，且位于该格所有已证实画面之外。
亮带、暗带共用的同一条边不重复计票。未绑定的模板预测保留在原记录中，不能跨过实测片基推定照片。

新条件计算将这两格的四个位置全部留出，按首次投影的相同上限重算。首轮与最终格点均须由两格
以外、前后都有的锚点独立达到满秩，模板、整数偏移和原格序不变。局部复测可以补边，不能成为
定位锚点。其它照片仍须独立测得 W，加入局部边对不能收窄原生宽度区间。两格完整分区与所有窗口
原始保护都进入全幅方案。保留原判断中的准入、邻接、宽高、短轴、逐格预算和整源安全检查。
本条件计算失败只能保留未决，不能据此排除原成员。

R 个角色、N 条原生边和分隔合计、T 条测线、A 个已确认纹理单元，检查预付
`1024+2R(N+R)+512(1+T)+16A` 次和 `16384+512(N+R)+4096R+512T` 字节。
条件投影另按上文首次投影计费，保留量另加 `8192+2048R` 字节。共同输出按源序逐格求所有存活
成员原始保护的交集，只扫描一次纹理单元。交集仅验证逐格包含，最终保护仍取并集。全量 M 条、
存活 K 条、F 格的原序号复核另预留 `256M+32A+128FK` 次，沿用原见证和预算复核上限。

上述原图分区还可核验一种完整假设是否必然穿过整道分隔。仍须内格、未连接且无偏移的同一直接锚点、
对侧未绑定、完整原峰、相邻无接触或重叠。仅有两区的锚点不能单独证明坐标或排除解释。其参考线须为
原图中线。把全部变体在锚点处的模型区间并入前述原生包络，用格式和各变体宽度的并集外推另一侧，
再并入所有对侧模型区间。两边均按最大斜率和整幅短轴半长向外扩展，原保护区间保持。
相邻两格须共享原测线序列，按两格完整范围和所有测线核对分隔，两侧不得相接。三个区域各须有一条
同测线的两格独立画面，六个原内容身份各异，整格均在分隔各自一侧且退足半局部核。只有整个对侧包络
越过分隔最远端且净距大于半局部核加 `1e-7 px`，才排除该历史绑定。报告保留对侧区间、分隔区间、
三条测线和六个原内容身份，按原分区及全部变体重放。复用原像素，另按变体数 V、测线数 T 和原画面
读数总数 A 从原成员预算预留 `64(1+V+T+A)`，不足不生成反证。

在同一张完整分区内，还可从未截断的分隔中心沿原测线一直读到内格的原始画面。每区只选同一测线
上两侧均有独立画面的最近一处，选择依据为原图格位置，原顺序处理并列。逐像素核对与原分隔的
重合段以及原画面的接点。由片基原色域第一次离开的位置，在过渡核范围内复查全部双尺度有符号接面。
所有接面向内扣除过渡核后，须有一整段局部核宽的片基在旧分隔读区之外，且连续接到分隔中心。
向外扣除过渡核后，连续像素须逐点离开片基、未落入扫描背景，并在首个局部核内通过原色和两个
尺度的测线画面核验。每区都保留实际读数、成功和失败以及所有接点。缺区、接触截断或断开均不提供反证。

此项只检验所有变体都只有一条同一原始定位边、没有邻接关系且另一边未绑定的内格。仍要求完整原峰、
两个独立区域、零偏移、原中线、无接续修正、同方向和同一物理宽度范围。每对原峰按各自测线
正负半像素求允许斜率，交集须非空，原联合直线域投影须处处落在原峰范围。再与全部实测方向、
拟合方向和直线域斜率取外包，达到设备角度上限则不使用。原始位置、保护域、原峰、直接绑定和
锚点模型全部分别投影至原参考线及三区的整条像素宽度。对侧按单原边裁切合同平移同一条线，
宽度取格式与所有变体完整区间的并集。每份未绑定模型的范围都须容纳原绑定平移后的完整范围。
只有参考线最大容纳宽度加保护量仍不足、三个实测位置也都必然越过各自完整的新增片基区间且
净距超过半局部核加 `1e-7 px`，才可排除该解释。保留六个独立画面身份和全部实测位置，原分区、
保护和出片条件保持不变。普通报告复算接面与同状态关系，黄金另从 TIFF 重读。报告 schema 为 344。

按画面读数 A、分隔数 D、原测线数 T，规划预付 `8192+256[A+D(1+T)]` 次和
`16384+1024[A+D(1+T)]` 字节。对每个内侧，三区共 B 个像素，最长读数 L，局部核 K，
原色域和全部色域分别有 F₀、F 个面，另付 `8192+(384+16F₀)B+3K(512+96F+32K)` 次，
保留 `8192+16B` 字节，临时空间另计 `(1024+64F+64K)L` 字节。原序号和高度读数先行。
同状态检查按已读侧数 S 和下述 N、V、R、P 预付 `64[1+A+S+T+V(1+2N)+R(P+T)]` 次。

若分隔向画面内延伸的接面读数不全，可独立检验原分隔本身（报告 schema 348）。仍要求上述
单一原生锚点和全部变体、同一条直线平移完整 W、原参考线容不下最小 W。按两格全部登记测线
取完整分隔外包，须包含未截断的原片基接面，三区各有一条同测线的独立画面对，六个画面身份
互异。延伸读数不提供额外边界。此时同时核验以下两个条件。

1. 保留每个原峰、参考线上的位置、保护、联合直线域和每个锚点模型。各自按距离投到最近的
   成对测线，按最大斜率和两端各半像素向外扩展，逐个平移完整 W。所有独立区间的外包都须
   超过整道分隔及保护量。
2. 在三区的每条成对测线上，分别求一条直线同时经过全部原峰的必要范围。各原峰按同样的
   斜率与半像素向外传播，交集必须非空。平移完整 W 后，三区都须越过整道分隔及保护量。

两项均保留半个局部核和 `1e-7 px` 的严格净距。遇到接面读数不全时才另计
`64(1+A+T+4R)` 次，沿用同状态片基反证的存储上限。普通报告用原峰、原分区和原始及后续
全部拟合复算两项证明。此检查不赋予单条边定位资格。

新增身份由原纹理和端部读取预留，最多两条扫描端记录和每格三个内容引用。原序号检查先执行，
其余检查仅用同一成员剩余工作量。对 N 格、V 个变体、T 条测线、R 个原峰、P 个直线域顶点，
扫描端每侧计 `16+(32+4P)V`，内格每侧先计 8，候选再计 `32[1+T+R+(1+V)(4+P+2N)]`。
同状态片基反证每条保留 4096 字节，其他每条 1024 字节。成员检查复用原读区和测线索引，无新增图像读取、搜索或求解。

原分区余额内，令 S 为测线含中点、合格纹理、原边、原带及其峰数之和，L 为含中点测线数，
计划计 `8192+512S(1+L)`。令 A 为读区面积，B 为横向列数，F 为色域面数，V 为内面直线域顶点数，
C 为原峰区间可选切点与测列组合上限，G、W 为短长核。每端预付
`65536+(512+16F)A+256(1+V)B+(128+16V+32(G+W))C`。原图按每点 12 字节、每条内面测线
512 字节另加 8192 字节留存，峰值另计规划、连通、色域及每批最多 16 行的计算空间。每份历史解释
另按变体和扫描边顶点数预付核验，额度不足保留原结论。

分隔两侧均接到实测外域时沿用原双轨证明。一侧没有完整外域时，`native_raster_divider_contact.py`
只复核贯穿全部原测线的同一四连通片基分量。连续一个核的原列须在同一侧接到 TIFF 边缘，在另一侧
通过完整双尺度检验接到同色外域。至少两道不同分隔须直接触边，所有这类分隔的朝向和外域颜色须一致。
双侧均有原始背景时逐侧核验。外域浅于过渡核时，要求 TIFF 边缘同一精确颜色沿长轴连续至少一个
局部核，且至少两道不同分隔在双侧独立测到完整背景。所有分隔的外域颜色一致。两侧颜色不同且
只有一侧具备完整平台时，另一侧短平台连同过渡全在一个过渡核内，才可按下述截断接面逐通道复核。
该短平台不给出第二份背景。两侧异色且均完整或均短时保持开放。遇到 TIFF 边缘
已落在接面内，仅当一个过渡核内原 RGB 三通道均单调向片基变化且末步各超过一个原码值时，才可
用于核验序号。只闭合选中连续段，截断本身不给出扫描轨、外缘锚点或尺寸权限。其余未确认像素保持开放。
每个实测核心面积为 A、列数为 L 时，附加核验预留 `4096+96A+512L` 次访问、`4096+512L` 字节保留量，
峰值另计 `4096+64A+2048L` 字节，复用同一批原 RGB 和已连通的片基掩码。报告 schema 为 293。

全部分隔都取得此类接点且没有未归属内容时，`native_raster_local_face.py` 可核验缺少角色的直接边。
至少两区支持的正宽暗带须有两条同一原查询的相反极性直接边，无接续约束。按完整位置区间核对，
两边之间须唯一包含一道实测接点，该接点也须只有一对登记边。截断接点和窄外域接点不用于补边。
每条原测线在接点中央列都须命中未延伸的四连通片基。受检侧须有完整测线、三区覆盖、一致的原峰极性，
且原拟合直线属于原联合物理域。在每条测线上以原拟合位置 x 核验 `floor(x)+1` 这一个像素切口。
x 和切口半像素坐标均须位于原峰区间。与片基核心重叠处逐值核对原 RGB，再按完整路径亮暗界和
两个尺度验证同一切口。逐线保存成功和失败，不另选斜率，不拼接不同切口。

只有全部测线通过的原边可按分隔序号和方向参加本格缺边的局部竞争。原有相反角色、其它候选、
原边完整误差、整格宽度、分区反证和后续投影仍各自生效。不得用于生成全局锚点、替伴边赋权或
直接改变输出资格。历史解释与当前排列走同一局部核验。普通报告重建原读区和顺序，黄金复读原 TIFF。
设带数 B、分隔数 N、测线数 T、接点总列数 C，令 `M=(1+N+2T)B+N(1+T)+C`。
规划预付 `8192+256M` 次访问及 `16384+512M` 字节暂存，保留后续序号检验额度。
每一侧的 P 个原像素和 V 个原线域顶点另付 `8192+512P+256(1+V)²` 次访问，
保留 `4096+16P+512T` 字节，峰值另含规划暂存及 `256P+512V` 字节。报告 schema 为 311。

**复核相邻照片之间的片基**。已有完整分区和至少两处独立原始定位时，复用上述唯一成对的
直接边。两边须各有三区原峰、不同采样身份、完整位置和方向域。按全幅两端的边际投影与联合
直线域保留最外界，并入所有原峰。仅研究两条边之间、原分隔核心两侧各至多一个局部核的范围。
两侧均须避开过渡并各有至少一个过渡核宽的空间。此时仅保存已测分区掩码及登记关系。
只有扫描背景分区路径已从两端读出整条照片范围，才沿原坐标读取这两段 RGB。逐侧重查片基色域、
四连通核心、全部测线与原墙相接、扫描外缘颜色和方向。截断、窄外缘及共用过渡不得获益。
其余未知位置按开放处理，重新验证八连通分区和两张照片各自全部原内容的归属。两面均通过且
顺序与原边编号一致时才可调整额外的片基保护。保留每张原始义务及标定栅格目标，先减共同空余，
再按原保护中心指示的差额只减较宽侧。不能借此缩减画面本身、替换竞争成员或补发输出资格。

对每对边，T 为原测线数、两边原峰总数和联合域顶点数之和。先付 `4096+128T` 次和
`8192+256T` 字节。仅合格读区再付 `4096+8A` 次，A 为原核心像素数，掩码保留
`4096+2 ceil(A/8)` 字节，暂存另计 `2A`。两侧新增像素数为 P，片基色域面数为 F，
含核心的总行数为 R，短轴宽 B。精测另付 `8192+(192+16F)P+8A` 次，保留 `8192+12P`
字节，暂存另计 `64(A+P)+32FR min(32,B)`。两次外缘和分区沿用各自预付规则。预算不足保留
原保护。报告重放已读两段、位置、归属和费用，黄金从原 TIFF 逐字节复核。

在上述分区中，`native_terminal_partition_size.py` 可独立量取首末两格。两个原终端须各自有唯一
完整内面、同一片基接触的单一画面分量、全部原测线的同向接点和三个空间区的原始内容格。接点须与
原边的联合物理直线域相容，内容格的坐标、原身份和空间区须接回对应分区。恢复边、截断端与补拟合
不能代替实测端。靠内的两道分隔各须有唯一登记的直接边与跨高度伴边。另从第三道分隔的原供样
公共内区复算双尺度片基色域并核验两道接面。四个材料组与四份原始峰集合须相互独立。保留两格
各自的完整宽度区间，沿用整源 W 的共同核验。只有同端所有有效读数一致确认的原格才可反证历史角色。

需要复核端格 H 时，在所有原测线均严格位于两面之间的片基内取一个短核宽的条带，复核原片基分量、
原外域及相邻分隔的外缘色。两侧扫描轨均接通后，沿用原上下边测量、成对覆盖及联合直线域要求。
单个扫描轨缺格的整格中位数仍未找到接点时，只有两侧外域同色、至少一整列从 TIFF 外缘直达横向
连续同色带、每列均在原间隙内形成同向跃迁并通过双尺度检验，才接受该格的连续切点。扫描轨本身
不能证明照片高度。终端尺寸测量不授予完整分区保护或自动资格。

首末格尺寸齐全、所有分隔都有原始外缘接点且无未归属内容时，`native_divider_stock_face.py`
可在两道供宽分隔之间核验有条件的直接边。只接受唯一登记的正宽暗带、原测线共同穿过的未延伸
片基和方向一致的原边对。复用双尺度片基接面测量，所有原峰须有同一物理直线域内的共同切点。
仅核验该面与登记伴边的局部用途，另一面单独核验。W 道墙、T 条测线、B 条材料带的计划按
`S=(W+2T+1)B+W(1+T)` 预付 `8192+256S` 次访问，`16384+512S` 字节覆盖接面读取期间的计划。

`native_terminal_partition_coverage.py` 要求两端外域与所有墙接点的扫描背景原色完全一致。
对每格从一侧墙的实测列到另一侧墙的实测列逐列检查上下扫描背景。首末端量至实测外域前沿加过渡
保护。两侧从 TIFF 边缘读到相邻接点最大深度再加一行，逐个复核接点。每侧只扣除最短连续同色段
减保护量，保存原判定掩码，任一分区失败均不给予整条覆盖。D 格计划预付 `4096+512D` 次访问及
`8192+4096D` 字节。C 列、P 个读点按轴向预付 `10P` 或 `16P` 加 `64C+512D` 次访问。
保留 `8192+4096D+8C+ceil(P/4)` 字节，长短轴 L、H 的临时量另加 `65536+4096D+48×64H+128L`。

只有原 Cross 的成员归属和投影完整时，才可把上述保护用于历史全集共同窗口。首末格各自的原边、
完整及有效位置、全部原峰和每个变体的绑定均须与对应实测格一致，才能用实测外域和材料墙约束
长轴推算的外扩。保留原保护及约束依据，合入完整短轴投影和整格可能画面，再按原尺寸重算窗口。
端格复核按 V 个变体、T 个原峰记录、E 条原边预付 `2048+128V+64T+32E`。各存活成员仍须分别
通过 W、H、Cross、准入及预算，所有原内容见证须落入共同输出。普通报告重放掩码、关联及共同
选择，开发报告复算完整成员，黄金复读原 TIFF。报告 schema 为 313。

原材料墙可复用片基色域整数索引。每块按尚需逐面检验的实际像素数计费，普通报告逐块用全部色域平面
核对结果。两端内面接点和原内容格各预留 256 字节，分隔读区、附加色域、整格原色、末端条带和接面
均在原分隔测量额度内先预留，保留后续历史序号扫描费用。普通报告重放读取次序、证据和工作量，
黄金复算原 TIFF。报告 schema 为 285。

使用有序原生接面的材料墙分区只需各原测线片基判定的交集。`native_stock_partition.py` 按原顺序
逐线登记，首条线测完全部计划行，后续只复测此前尚未否决的行。保留原行号和不相接读区，记录每行
首个失败值或全部成功值。中位数仍按原核内两个中央值之和存为小端无符号 32 位数，全部颜色平面、
物理长度及读区两端闭合条件不变。需要完整颜色曲线的其他登记仍保留全量中位数。
以计划行 R、测线 T、原读区 J、步长 S、核宽 K 和平面 F 计，预付
`4096+64(R+J+T)+16RT` 次访问，逐线按待测行 N 预付 `N(64SK+48+16F+8S)`。
保留量 `B=4096+24RT`，索引、两份编码及取样峰共
`8192+128R+64(F+J+T)+2B+64R(SK+F+S)` 字节。任一步超界均不返回部分交集。

整条片带两端宽度已实测、每堵内墙都有同色扫描外缘接点时，`native_guarded_scene_rays.py` 可沿
相邻两堵墙之间的原测线复核实际画面。只取原库存中整体属于同一连通分区的内容格。沿长轴将分区
等分八段，每条测线在每段至多取一格，前半取靠片头的一格，后半取靠片尾的一格。空段留空。
不使用首末分区，不把无纹理当作空白格。取样计划按原内容格 C、分区 D、测线 T 预付
`8192+128(C(T+2)+DT)` 次访问和 `8192+512C+4096DT` 字节。至多 `8(D−2)T` 条原读数按既有
场景测线长度、全部片基平面和滑动核逐项计费。原像素及两个核宽的滑动中位数须分别与供样和两组
独立片基色域分离，整条原测线读数也须与扫描外域分离。失败读数保留，不能用作画面证据。

三组色域有 F 个平面，P 个原像素、长核 K、测线 R 时，可先用每组沿 RGB 各正方向法向分量最大的
平面核验全部原色和两种中位数。仅当该组已有平面距离超过两倍原码值保护量才免去其余平面复算。
索引预付 `8192+64F+(512+288×3+64K)P`，先确认余量还可容纳最坏 `96FP`。各组剩余 U 个样本按
该组全部 f 个平面预付 `32Uf`，每批至多 64 个，沿用原判据。索引峰值在原预算上增加
`4096F+1536P+512R` 字节。无索引余量时按原逐线测量成本判断是否可读。

在此分区内，原测线上跨越已证实片基墙的无方向直接角色可由三区同侧反证，独立于有无画面测线。
照片内部的角色还可由三区同照片原画面反证。无方向角色逐条使用原峰和实际变体的完整位置并集，
有方向角色沿用 `native_guarded_lattice_scene.py` 全部原峰、角度、保护域和每个变体的模型投影。
这些反证只适用于同一角色，不授权推算另一侧、补齐格序或生成窗口。普通报告从原分区重放测线和角色来源，
开发报告复算全部历史变体，黄金验证复读原 TIFF。报告 schema 为 308。

已签认的同照片起末面可以核验历史角色。只有原边在全部实际几何中保持同一角色，且在已签认原测线上完整
偏离正确分隔的整个读区和测量余量时，才记录具名反证。使用原片基供样的分隔也可复测两面以恢复一次已登记
邻接。补全发生在当事成员的原投影之后，沿用同一位置、角色、相位锚点和已登记伴边重新拟合。

`native_guarded_scene_aperture.py` 只复测同一道实测分隔上有登记伴边且覆盖不足的原边。在实测扫描轨内，
两侧场景核验采用同一照片的三个原图单元作为连通锚点。每条原测线都须有同一场景分量在短轴两侧的原像素，
其最不利位置按完整原边区间和物理角度上界传播后仍须包住该线的整个像素单元。消费时使用当事成员的原边、
伴边、照片序号和实际绑定范围重新核对。此证明提供局部边的 aperture 域，尺寸、角色和原联合几何仍须分别成立。

`native_guarded_optical_coverage.py` 在已闭合分隔和实测采样末端之间逐列确认可排除的扫描背景，未知像素保留。
当原 Cross 的成员关联和投影完整而局部精修仍未闭合时，逐格合并该保护与成员原有 mandatory，按原尺寸及采样
权限重算固定窗口。整组裁切同时要求每一活成员本人的宽高、原边、Cross、准入及预算有效，共有 W/H 由独立实测
给出。源测量、关系和裁切费用分别在原读取或核验前预留。普通报告重放源保护、原读数及生产共同选择，开发
报告重放全部历史成员，黄金从原 TIFF 独立复测。通过完整内容、整源 Candidate／Decision 和预算后直接写出正式
TIFF。报告 schema 为 275。

原成对短轴测线仍满足三区原多数，但恰多缺一条且原间距规则时，可以追加每个相邻测线之间的固定中点。
原缺测保持未知。原首尾成对读数和结合后不大于原测线步长的连续覆盖必须成立；两侧原样本共同进入同一个
完整直线域。各补测按原深度、RGB 和连通费用预付；任一应补分区超界或仍有多个独立合格高度时，共有高度未决。
局部场景原计划在完整误差范围下没有可用像素时，可在同一读取框内从距画面最近的可能边界向画面侧取样。
同一场景连通分量、具名伴边和整条原测线仍须通过，传播仍使用原边完整区间的最大位移。

当长轴已独立获权且 Cross 仅缺纵向覆盖时，`template_current_output.py` 可核验已完整测得的同源扫描轨、
物理分隔、分区顺序和逐格可见保护。每条原长边须与自己的分区相容，部分长边须有实际原场景和登记伴边。
以当前有效的固定尺寸合并每格完整的原裁切保护和实测保护；有足够余量并通过原内容与整源 Gate 后才可写出 TIFF。
原 Cross 结果及条件解释继续保存。普通报告从原裁切与已验证的分区读数重算窗口，开发报告同时核对启动预算。
报告 schema 为 276。

历史核验可在同一 lane 复用原短轴对侧拟合。原查询、登记观察、原锚边、参考坐标、轴、尺度及完整 H 输入
一致时，共用原逐线选择、拟合和拒绝记录。每份解释仍先按自身长轴范围决定哪些锚边适用，并独立核验后续
Cross、原几何保护和输出。复用最多预留 128 KiB；每份历史成员沿用原逻辑工作上界。
短轴一致方向预检使用原测线数作为分母。原生边的测线至多覆盖一半时，无法取得严格多数。
全量原登记和原始资格继续保留，只为可能增加一致方向证据的原边预留并执行逐线核验。

原生长轴已独立闭合且完整短轴仍有多种解释时，`native_scoped_optical_coverage.py` 可沿同一分隔证明的两侧
连续扫描轨核验每格的原图外部。逐格只扫描已获权的完整原生长轴区间与实测分隔区的交集，所有采样列所在
区块须同时具备两侧原轨。色带读数导致固定窗口余量不足时，只复测挡住窗口的原列。原列上的有符号切点须与
同一区块的已关联扫描轨一致，使用原短、长对比核和到 TIFF 边缘的完整外侧后缀核验，保留测量核和未知像素。
每张固定裁切覆盖实测物理保护与原 placement 的完整保护，尺寸、相邻画面的内容核验和两级 Gate 继续执行。
此证明不授予首末扫描端点或新的尺寸权。普通和开发报告核对原分隔、逐格 native domain、原列取样、固定窗口和
完整费用。黄金验证另从同一原 TIFF 复算。报告 schema 为 271。

两端均无实测绑定、均由序列推算且无原生分区替代的照片，可以区分采样范围和成片额外保护。
采样仍使用原长轴范围。只有完整扫描轨测量、直接联合格点约束与原解释、方向、序号逐项对应，
并已投影全部可行状态时，才在成片阶段复核倾斜余量。长短轴均取可行域、名义框和原强制保护的
全部顶点，短轴另含实测范围。按三个参考位置到最远短轴端点的距离乘最大可测斜率向上取整，
再保留一个过渡核。仅从偏宽侧减去超出上述保护的额外范围，至多到名义两端均衡为止。其他成员、
原强制保护和实测短轴均不改变。报告以 `acquisition_spans` 保存发生变化前的读区，逐格重放。
设格数 N、联合约束数 C、三组多边形总顶点数 V，令 U 为 `V+N(1+C)`。从余量中预留
`8192+512U` 次访问和 `16384+512U` 字节，留存 `4096+256N` 字节。余额不足时沿用原范围。

一端的不透光引片到达原 TIFF 边缘时，`native_clipped_optical_ordinals.py` 可在同一长轴竞争测量中闭合完整分区。
先用全部原测线的同向接面确定引片观测区。引片在最外两条原测线之间须连续，允许被不透光材料包围的孤立坏像素。
引片与同一对实测扫描边轨相接，外侧剩余长度加入斜率和测量核余量后须小于完整照片 W 下界。另一端须有绑定
原测线的真实扫描接面和全宽连续背景。用该接面内侧的独立片基供样找齐贯通的内部分隔，同次读数中与已证实扫描
边轨相接的原接点均进入完整分区。分区须覆盖已确认的格数，所有登记画面须各归一格。引片一侧与首道分隔相接的
两个独立场景用于核验该格边角色。各格短轴只排除在原连续边轨和该格逐列读数上均成立的扫描背景。

实测长轴分区作为 Nominal Grid 的绝对约束，保留在同一联合拟合和输出投影中。原生边、原 W/H 权限和直接 rank
沿用各自证据。全图 Cross 已获准采用外框且原局部成员还有缺口时，当前 primary 可复用原联合投影核验所有固定窗口。
实际窗口须覆盖每格实测范围、各原生边所有实测线的完整区间和有效保护域，按第 10 节核验留边，并重算原外框对应的
孔面风险。原 Cross 的成员及其缺口照实记录。合格窗口仍经过内容、余量和两级 Gate。

引片连续性、分隔原 RGB、原场景接点、末端色域、逐列外域及后续关联均从原长轴竞争额度预付。当前窗口复用已经
物化的联合投影，窗口计算、复验和保留量使用当前 primary 的原额度。普通与开发报告重放分区、关联、实际窗口及
原费用，黄金验证从原 TIFF 重做测量。报告 schema 为 269。

真实 TIFF 末端的已采扫描背景不足以容纳完整宽核时，`native_terminal_stock_faces.py` 先核验末端全宽
原像素及各条原测线共有的 RGB 外域。片基的原内外两面须分别接到同一个横贯读区的原色分量，外面仍核验
完整短核、实际可采的宽核、有符号原过渡及独立外域色差。内面保留两个完整核和三个区域的原画面核验。
原片基到真实 TIFF 边缘间的完整区域继续进入裁切保护。普通和开发报告重放末端全宽原 RGB、各条原接面、
原色分量和完整源费用。

`native_contact_material.py` 可以用覆盖两个区域的原暗带安排一次局部接触反证测量。补测逐带重验原片基
连接和两侧照片的可达边界，并要求真实画面在独立区域跨过假定共边。原暗带只用于安排这项读数，需由上述
原图正证才撤销共边解释。长轴边角色、独立尺寸、裁切内容与安全权限沿用各自的验证。报告 schema 为 262。

有符号外域测量只计算已登记切点范围的短窗、宽窗，同时用切点外侧的全段原像素核验亮度下界。
片基颜色复测只对仍可通过双尺度对比的坐标计算两侧颜色中位数，原有像素窗口和判定条件保持一致。

`native_interior_separator.py` 复核原暗色分隔里的候选照片起始边。前一照片的原结束边须覆盖三个区域，
后一照片的原候选起始边及两边的配对材料读数须覆盖两个区域。复用前一阶段已登记的过渡索引，只为
实际检查的暗带和原生边引用预留规划费用。先用完整候选直线域检查原内容单元的范围。未发现可能位于
起始边外侧的原内容单元时结束本阶段。原暗带 RGB 供样、已登记画面单元的保留和连通测量均须经过此项检查。
独立原暗带供样后，当前片基核心须连到真实 TIFF 双侧。局部读区须重现同一核心，并分别接到两个各含
三地区原场景的分量。
后一画面的完整原内容单元位于候选起始边全部原方向及位置的外侧时，该原边的 START 用法和对应分隔的
邻接会被反证。原材料账本保留全部观察，当前相位在已核验的邻接中重算。普通和开发报告从原供样、核心、
局部掩码和场景重放反证，并核对同一源工作账本。裁切资格继续由各轴的独立证据、完整保护及整源检查决定。

低坐标端的外缘经原图复核后，`native_curved_aperture.py` 从已登记的原测线读取不透光引片及其首个明暗过渡。
测量范围由该端原图接点、第一道已确认分隔和三个横向区的原占据观察共同确定。两个尺度的有符号过渡必须
各自连到全套原测线。原引片的连续不透光测量需连到同一片基连通域，另一侧需连到同一画面的三个原场景格。
只在片基和画面两侧均有连接的源列登记过渡区间，保留端翼与其他缺测列的不确定范围。
引片接面及跨度独立于候选直线。已连接的原场景格可用于反证同一序号的历史边角色，须比较全部实际原始和
后续几何。该测量的权限限于原图接面、场景归属及其反证。宽高、裁切保护和 Gate 继续读取各自的独立证明。
原测线、局部接面及场景读数共用分区剩余额度。报告保存实际测量范围、掩码、每列区间和付费阶段，
普通与开发验证均重放原来源连接、三个场景格及完整的费用顺序。

`CommonPhaseOutput` 仅在单 lane 的实际原图分区、完整历史集合、独立共同 W/H、全部 aperture 成员预算及
逐序号纹理保护均成立时生成。正式身份归属于共同裁切，原长轴解释继续保留。选中前使用实际共同多边形执行
内容核验，选中后继续通过整源 Candidate／Decision Gate 和原 TIFF 写出流程。

完整历史验证自报告 schema 195 起提供。schema 240 保存原图分区、共用工作账本、原生外缘接头、局部短边
和片基前沿反证、同照片的接缝与重叠反证、长引片测线和原始 RGB 中位数、引片曲面接点、首尾独立宽度边对、
片材接续和正式共同选择。
直接分区来源保存原料测量、真实末端、原场景登记、已付费的局部读区、分隔掩码和独立边对关联。
报告校验复算采集时的掩码摘要，并重放读区、掩码连通性和分区。
弯曲分隔路径保存原锚点归属、片基颜色过滤与原连通掩码、完整场景格、未归属项和单侧原峰连接。
外缘复核另保存实际色域、原 RGB 测线和已获权分隔接面身份。报告以原坐标、极性与读区重放接点、
分隔计划、片基颜色供体和逐侧角色关联。
普通报告从原注册测量重放读区、分隔、原峰关联和实际费用，开发详情重放全部历史成员。
黄金记录与汇总版本见第 14 节。
`PhotoGeometryDetectionResult.complete_phase_validation_requested` 使用严格 bool，
由既有 `RunConfig.development_detail` 传入并保存到 `photo_geometry`。普通运行保留完整 producer 账本、
已有提案、独立 Review 方案与两级 Gate。前置证明实际启动时共同保存 `complete_phase_live_bytes` 和
`complete_phase_output`。开发详情对其余未闭合的多解请求后置诊断，普通与开发流程得到同一正式选择。
已请求时，当前有 runner 且 phase 未 resolved 的 lane 保存完整 proof，包括 unavailable／bound-exceeded。
未启动时值为 `null`。开发报告保留反证分区、条件成员证明与原注册输入，
用同一纯 owner 重放全部 producer 和独立成员，再比对结果、缺口和工作。请求标记与报告 detail 绑定，
不得将开发报告改成未请求以跳过重放。成员 Cross 只重复自身 H／纵向域、best/runner、
求解 receipt 和成员覆盖状态，共享原生测量仍归 lane，不在每个成员中复制全部原始线。
外部重放恢复已有物理线及粗支撑的 run-local key，并保留已有编号；新证明编号允许双射重命名，已登记原生边界、source
state、interval、成员和引用关系必须一致。编号预留只防止碰撞，不能产生证据或权限。
`template-cross-direction` 先按自身有序 observation 列表核对组合身份，再用同一双射比较成员；
它不是新的自由编号空间。完整角度、角色、原始点、坐标和保护原生 ID 不因组合编号而豁免。
成员注册线集合按角色、物理线类型与原生 transition 集合排序；新增线的运行内编号变化不得改变集合次序。

## 12. 工作量、性能与 TIFF

原生 Frame 输出在单个成员内，按同一短轴位置、斜率和测量跨度复用边界保护计算。至多保留 512 条结果，
按 524,288 bytes 计入该阶段临时峰值，成员结束即释放。预算余量不足或缓存已满时，后续相同表达式按原公式
逐次计算。原测线、联合状态、裁切窗口和数值工作上界沿用同一合同。
同一帧的方向极值由原测角区间计算一次。闭合期间保留两轴联合约束和全部测线，先求决定测线准入的
长轴两端。公共支撑外域每轮检查一次，准入收敛后再在各状态实际端点投影上下保护及四角偏移。

原生纹理在私有差分数组内取绝对值，按原顺序做 float64 加法归约和除法。已通过精确网格检查的
float32 亮度乘以精确的二次幂转换为定点数。两轴 int64 前缀仅覆写本次核独占的定点数组与中间和，
原 RGB 和亮度只读。原始窗口完全位于一个响应块内时，连贯响应也无需拼接。原分块、工作上界、
峰值预留与逐窗口记账保持。

分隔带原生边对补测在 Sequence 连接后预检源余额。每份原边对的原像素面积为 `N`，测线单元数为
`T`，按 `160N+128(T+1)²` 次值访问和 `72N+65536` bytes 加原父项元数据预留。成功与失败读数均
计入源池，保存的连通域、顶点与原父项共同占用晚期内存。普通报告重放连通域与同测线间距，开发报告
另以全部原峰、条片范围及已发生费用重建原准入顺序。全部工作使用现有上限。

同一边对追加通道复核前按 `192N+512(T+1)²` 次值访问和 `128N+65536` 字节核对源余额。
只要开始复核就计费，成功时在原亮度掩码外保留两面各三份通道掩码，按实际编码长度计入存储。
余额不足只保留原测量，不授予未证明的正间距。报告 schema 377 重放通道交集、原峰归属、
联合直线域和间隔，复算各次复核的访问量与峰值。

两次 aggregate edge 解析按 cross-height、broad 的原顺序各保存一份 `AggregateEdgeWork`。
原生 polarity 完成后的实际 source 余额和仍活输入构成首阶段上限；下一阶段扣除已执行费用、加上
前阶段保留量。规划、来源元数据、完整物理域检查及结果物化均先预检，计入原 value／临时存储池。
右域 V 个顶点产生至多 `H=2V+4` 个半平面；左域 U 个顶点的裁剪顶点访问上界为
`H(U+1)+H(H-1)/2`，支撑投影为 `2V+V²`，reference 变换为 V 次。
裁剪中原 tuple、输出 list、返回 tuple 与右域支撑数组的共存数值槽上界为
`3(U+H)+3V+8`；同次所有候选检查先按完整输入求上界，不逐个争抢余额或保留成功前缀。
空 aggregate 阶段显式记录完成及零费用。资源失败保留原始边、已付费用和较高峰值，整阶段不发布
resolution；不能选择正式输出，`observation_completeness` 与 `producer_coverage` 明确阻断。
普通报告保存两阶段状态，开发报告从原 polarity 观察、全部 query／raw edge 与实际 source 余额重放
全部匹配、失败和费用，再重建 material／placement。后续连接、精测及输出统一扣除实际已付费用，
存活量按同一 source 前缀取峰，避免重复叠加。当前报告 schema 为 195。

短轴邻域连接的规划、原峰核对、整批密集测量、候选清单、物理传播、最终 polygon／精确 raw 凸包与
所有共享成员的后续消费容量均进入原 source pixel／value 和临时存储池。先保留既有 output-size／
partial-role 工作容量，不重写已经付费的 early Frame receipt。唯一行只裁剪一次；每次竞争传播都核验
完整剩余竞争行，每次非终止传播至少排除一个峰，因此有有限的事前工作上界。完整请求整体预检，
资源失败不交出成功证明前缀；已有测量、失败费用、较高历史峰及真实仍活 body 继续记账。
Bridge 的 streaming scratch 释放后不再与输出 scratch 叠加；源证明和完整峰 payload 仍在晚期阶段存活。
输出 attempt 是该证明的唯一报告 owner，后续独立 Review 消费已执行工作、预留容量与像素费用，
报告按原 source／query、完整桥接 payload 和同一预算重放，不能只信任成功摘要。报告 schema 为 195。

Source 轴状态合并只处理既有二维凸域，不增加 TIFF query、拟合、LP 或缓存。右域有 V 个顶点时，
两轴投影和边法向支撑区间至多产生 `2V+4` 个半平面；与 U 顶点左域相交的工作为 `O(V(U+V))`，
同时存活的顶点／投影临时量为 `O(U+V)`，随本次合并释放。点／线段由同一闭集裁剪处理，不用面积阈值
重建非退化域；联合坐标只沿用 `1e-12` 算术容差。当前至多两条 lane，单 lane 直接使用其原 source 状态。

原始来源值与临时存储在每段原图分区测量前从同一 source 余额预留。原生颜色、实际两侧连通、
终端纹理和同一材料面采样共用此余额，同一路原测线的左右侧翼复用已完成的光谱距离。
拒绝的预约在读取前停止，已发生的工作继续计入后续 Sequence、Cross 和输出阶段。
完整历史成员资格验证沿用六百万工作和同一 source 内存池。正式共同输出预留已存活的前置证据，逐序号
原图纹理与共同预算复核也受全集工作上限。已做过的短轴核验只有在原测量和完整照片边界事实逐项相同的
情况下才可复用已完成的拒绝结论，交叉复用不会授予任何候选新的正面资格。

普通独立几何核验从编译时原一百万工作上限预留余额，基础上界仍为
`Q + 512R × max(6,R) + 4096 + 4`；原基础与新增余额之和不超过一百万。
捕获初始 source、逐层冻结长度规划、membership 元数据覆盖、准入、native／Grid 投影及共享核验
共同消费这一个余额，不借历史六百万池或重置逐阶段额度。新增 LP 仅用于实际适用的 native／Grid
关系，每关系至多两次；原像素／值访问池与查询、拟合、候选上限不增加。整批费用及临时量在 coverage、
admission、LP 和 proof 构造前预留，不足保留已发生规划费用并返回未通过，不产生成功前缀。
初始 source 的保留量为 `2048+256(V_W+V_H)+32I_W`，捕获 scratch 为 4096 bytes；核验的新固定
receipt 与 source 父引用按 `4096+256F+640` 预留，变量 proof 由本次 work 另计。初始捕获与核验发生时
还预留已启动早期 Frame 的真实保留 body；后续 Frame、尺寸恢复和完整历史诊断继续消费仍活的新记录。
已释放 scratch 仅进入阶段峰值，不再次计入持有量；所有新增峰值仍受原 `10N+32 MiB` 上限约束。

连接完整 Frame 的 source-W 证明在构造及 raw／物理域重放前，按全部冻结输入长度预检保留量和
值访问上界；原 native／band／密集 payload 由同一 source 共享，不复制或重复申报。新引用、角色与
轴状态快照及缓存结果由 `source_width_chain_retained_bytes` 计入持续晚期存储；
`source_width_chain_value_visit_bound` 计入原 source pixel／value 共同池。原 phase、Cross membership
和后续照片支撑与该保留量共同存活时仍须合并核验。历史成员消费自身剩余工作及内存池，成功与失败
body 的原父证据和全部已执行费用均重放；预算不足在构造前记录
`connected_native_chain_work_bound_exceeded`，raw 不独立则保留失败 body，不能以失败清零成本。
候选无关的 Cross 原始登记只运行一次，先于 W 预检产生可准确预留的输入；phase-dependent
membership 仍在既有早期照片优先登记之后运行，resolved 与未 resolved 的原流程均保留，额度不增加。
W 证明的晚期内存准入扣除 `late_stage_peak_temporary_bytes`、原 phase 峰值和完整后续 membership
预留；已经释放的 Sequence 响应矩阵不再占用晚期额度。原测量历史峰值仍单独保留并接受 source 上限
核验，连接证明的保留量和成功／失败费用继续进入后续全部阶段，不减少原始输入或未来预留。
后续照片支撑的同一晚期预算也消费该保留量；生产、prepared lane 和外部报告回读均从完整
`TemplateMeasurementWorkReceipt` 重建，不以已经释放的历史响应峰值扣减当前可用量。早期登记的
原历史峰值、未来 membership 预留、已启动 scope 存储和独立照片域准入仍分别核验。

Frame 早期登记、晚期 collector 和全局共同尺寸恢复分别使用当前仍活父对象的保守上界，
不把 `combined_measurement_peak` 的已释放 Sequence scratch 再与新分配相加。早期基数为
`M_E + P + R_C`：`M_E` 由原 late measurement owner 重建，但不含尚未创建的 association／continuity；
`P` 保留原 phase 峰值上界；`R_C` 用原 membership ID 账本恢复登记当时的完整 Cross 元数据。
未来 membership 预留及 Frame 自己的登记／solver 存储仍由原 owner 另计。
晚期基数为 `M_L + P + K + R_M + D + R_D + R_base + R_current + R_fits + R_proposals`。
`M_L` 消费完整 `late_stage_peak_temporary_bytes`，已包含 source-W chain；K／D 保守保留原 membership／
照片支撑峰值，R_M／R_D 另保留其已返回证明。Base、current Cross 的实际 binding／observation／family／
失败数值 receipt／local scope 按 `template_registration.py` 的唯一长度计量 owner 计算，借用的原像素、
measurement、membership 和照片支撑 body 不在此重复展开。原 global fit 元数据沿用 Frame solver
的 `8192 + 256T` 每 fit 上界；primary、phase runner、Cross runner、family 四个既有方案位置统一用
`photo_frame_output_storage_bounds` 预留。共同方案和独立 Review 的额外保留量继续由调用方另计。
这些父对象同时存活，不能用彼此的 max 代替求和；允许保守重复计量，不增加缓存、候选或资源上限。
最终 placement 总峰值分别取原历史峰和新阶段实际启动峰的最大值；早期登记继续存活时只叠加
当前保守活集。Runtime DTO、Frame 回读与全局尺寸恢复回读均显式拒绝抹去较高的原历史峰。

照片范围空间证明不新增像素查询、直线拟合、搜索自由度或缓存。进入前按全部原登记边、联合域顶点、
原始 transition、trace 和观察数规划整批 metadata 工作；观察数乘 requested Frame 数不得超过原
`MAX_CROSS_PAIRS`，临时量使用同一 lane 编译的 `10N+32 MiB` 上限。历史成员再受原完整集合剩余
工作和内存上限约束，不额外扩容。无法容纳整批则保留原路径，不授予成功前缀；尚未启动的可选阶段
不计已完成工作，启动后即保留完整计划检查和已启动的原生域／家族核验费用。保留证明及工作峰值进入
同一 placement／历史成员 receipt，报告重放相同约束。

原生强峰关联继续使用原数值搜索的 `5P²`、路径数 P、深度和动态引用／顶点上限；其 P 为这份强峰
输入的真实数量。Photo 整批预规划仍用过滤前完整视图的 P／T，额外搜索、路径投影与父核验的工作界为
`128(P+T+1)²+128P²(T+1)+512P(T+1)²`。额外编译、数值临时量与候选区域空间在 tracking 启动前按
`65536+512P+128PT+128T+16[min(P,T)(2T+4)+4T+10]` bytes 预留；原混合／signed 空间继续保留。
能以单个整数 limb 保存的密集原峰组可沿斜率扫描。构建原相邻测线连通分量时同时核对竞争测线数，
原峰多于完整测线且至少三条测线存在竞争的分量才启动扫描规划。
同测线各原峰区间向外舍入后须互斥。任一可行直线可平移到路径成员中最高的下界，因此逐个下界锚点
扫描保守斜率域可覆盖原路径全集。三区测线配额先按独立 trace 的必要外包收紧，事件保留闭区间端点。
只交付通过原相邻测线连通、三区配额和原物理区间严格内点核验的完整极大集合。任一极大集合缺证时，
原裁剪搜索可使用同池余额。扫描已付的点对、排序、数值位图和成员访问保留，阶段临时量按实际同存
预检。后续逐路径物理域、登记、竞争与输出条件继续独立核验。
每份结果和失败工作按 `4096+64E+64T+16L+16C` bytes 保留，E 为真实强峰数、L 为全部路径原始 ID
引用数、C 为满足连续性及两端覆盖的路径数。此项单列 `native_peak_association_retained_byte_bound`，
进入原 membership 前缀、仍活 stage、后续 solver 与 coherent role 的同存检查；不新增资源池或上限。
尚未登记的结果由 stage／collection 的 `unregistered_peak_associations` 保存，已登记的只由对应
registration 保存；Runtime 父核对完整原查询、强峰身份、全部原 lattice 和路径支持，不重复完整搜索。
开发报告继续从同一原始测量重放整个原生产阶段，不提供较易通过的关联路径。

独立原生路径未被现有完整观察覆盖时，逐照片登记可在冻结 membership 前尝试一次完整拟合。路径
须来自当前照片同角色的完整原峰记录，且原始已登记 run 的原峰集合须与路径相等。原稳健观察须保留，
具备该角色和联合物理域，且确实仅包含路径的部分原峰。完整拟合复用原稳健收据并核对全部未经扩张的
原始位置区间。成功观察须具备三段支持、跨原测线连续性及同角色资格。原观察、原家族和新增观察共同
参加后续竞争、保护范围、共同窗口及预算判断。拟合失败留存数值收据，未覆盖路径继续阻断共同输出。
普通和开发报告从原 `CROSS_BASELINE` 及上下 corridor 重建该路径、原登记与完整拟合。普通报告优先
复用已有的三个完整测量父项。报告 schema 为 204。

逐照片重拟合消费原 lane 剩余的每侧 registered runs、solver observations、4096 membership visits
及 Cross pairs／fits 额度，不按照片重置；每份 membership receipt 保存其初始剩余额度与此前保留量。
替代 anchor 的新增元数据由同一 source `128N` 余额支付，不把数值搜索次数等同于列表、排序和
完整 raw 重建费用。准入分两阶段，不按全部追踪 runs 假定存在替代分组。第一张照片拟合前，按每张
完整原 profile 的 R 个 runs、P 个 raw 点为原有拟合及 parent 快照冻结基础存储
`B0=65536+64P+3R(8192+512P+128R)+R(8192+256P+256R)` bytes；全部 B0、最大单张 B0、仍活父项
及后续全图预留共同通过后才开始拟合。令 `L(x)=max(1,bit_length(x))`，基础 metadata 预付
`1536+128(R+1)(P+R+1)L(P+R+1)` 次访问；其中新增固定 512 次覆盖拟合前缀的构造、两角色预算及
完整顺序对账，原整批请求保存在
`anchor_competition_metadata_plan_visit_bounds`。
令 E 为该照片两角色合格原生路径数，T 为登记测线数，最多尝试 `F=min(R,E)` 份独立路径拟合。
另预留 `F(8192+256P)` bytes 账本与 `256F(min(P,T)+2)² L(min(P,T)+2)` 次数值访问，
纳入同一存储及 `128N` 余额。在任一角色的完整请求超出本地 `2R` 保守余量时，两侧整批均不启动。
单次尝试占一次拟合及物理约束额度，消耗连同原家族一起进入后续 membership 和照片顺序前缀。
每张照片的原始登记完成后，第二阶段只消费其真实冻结的全部 parent。各 scope 的 A 个原子、H 个独立
anchor、P_s 个 raw、D 个原子 raw 引用固定；可选变量数分别为 alternatives 的 A 或 fixed-all 的 A−H。
没有 anchor 时组数界为零，否则 `G_s=min(V+1,2^variables)`；同张照片全部 scope 共享剩余 V 次访问，
总组数界 `Γ=min(V+S,ΣG_s)`，S 为真实 parent 数。各组必须分别保留来源，不能以唯一拟合并集数替代。
alternatives 每组预留 `8192+384A+128P_s` bytes；其余固定 anchor 组沿用保守 raw／数值展开，预留
`8192+384A+256P_s+64D` bytes。总量取逐 scope 上界之和与 Γ 乘最大单组上界的较小者。
结转拟合可能超过本张原 `3R` 本体预留，另在启动前按完整 parent 预留新增观察、binding、数值及
原始区间本体。令本角色组数界为 B_r、原不同 family 并集数为 F_r、前序剩余稳健拟合额度为 C_r，
新增本体份数界为 `U=min(Γ,Σ_role min(C_r,max(0,B_r-max(0,2R_r−F_r))))`，逐份预留
`65536+4096(P+T)+512R+32len(scope_id)` bytes。该界覆盖两份 8192-byte 固定头、完整原始／trace
区间、至多 `2P+4` 个物理顶点及拟合 scratch；family 来源分叉由原组预留另计，后续 coherent proof
仍单独准入。没有 parent 或没有可能超本人额度的组时此项为零；不为未出现的分组分配虚构本体。
完整输入、DFS、oracle、可选索引、返回组及 scratch 由原 `_identity_memory_plan` 另行预留；输入采用
完整 native raw 数和完整本地 lattice 长度的上界，不借另一份测量。可选变量索引按真实 A 或 A−H 规划。
第二阶段 metadata 包含每 scope 的输入／构造费用、最多五次 group/raw 并集重建、两次输出覆盖核验、
两次 scope／family 构造、完整组排序和逐原子 raw group 排序；唯一数值 owner 为
`template_photo_frame_resources.py`，不以实际 oracle 次数代替这些工作，也不新增资源池。
`PhotoFrameMembershipAdmission` 冻结 scope、原 V／存储前缀、完整请求及调用时剩余内存／metadata。
额外峰值预留两份 scope／family 空间及仍活搜索前缀；仍活基础对象和此前已准入分组不得清零。
通过后才运行原 membership 及其整批拟合预检。准入失败仍保留已执行 canonical 观察、parent、拟合工作
及完整请求；仅最后一个已登记 Frame 可有 `membership_receipt=null`，且必须与整批明确的内存／source
资源失败一致。它不能冒充空的 COMPLETE 搜索；完整或独立路径缺口批次都拒绝这种未执行 membership。
已准入的基础及分组费用在后续失败时仍保存；与 coherent role 费用之和由 `source_value_visit_bound`
传播至 source receipt、后续测量、尺寸恢复及报告重放。alternatives 来源记录继续借用 canonical raw
tuple 和原数值 cache，保留全部来源 header；失败数值也不遗漏，不改变全图 fixed-all 行为或权限。
原登记 header 另为完整 raw 身份 tuple 预留 `64P` bytes。整批登记返回后，prepared profiles 和拟合 scratch
已释放；后续全图搜索、原始 source 捕获及后置核验只保留真实返回 body 的上界，不能把未使用的 Γ
预留继续当作活内存。整批内每张照片的 membership 返回后，立即清除本人 prepared profile 的容器与
局部引用；没有后续消费者的 profile 不再继续存活。令本人返回量为 `R_i`，下一张保留
`Σ未登记 B0_i+Σ前序 R_i`，不把前序完整 Γ 请求当作持续分配。
下一张 membership 的真实前缀为原初始前缀、共享 domain／原生关联 body 与 `Σ前序 R_i`；
已执行 visits、metadata、拟合消耗均不返还。首次拟合前仍预检全部原 B0；顺序 membership 准入
继续保留原最大单张 B0 scratch guard，父项和未来全图预留保持。未登记 profile 的 B0 不能提前释放。
`registration_retained_byte_bounds` 继续保存每张完整请求；`work.retained_byte_bound` 保存上述保守
同存量及后续 coherent／solver 预留。Coherent 规划、投影、solver 与报告回读逐阶段重放同一存活账本，
每张实际返回量仍须不超过其原完整计划及当前存活界，不能只增加下一张的 available 数字。
每份 Frame 的返回量为 `16384+64P+16T` 加完整 Cross body、全部 membership scope 返回量及
coherent receipt 的额外元数据。每份 coherent witness 已由 Cross binding 计一次；receipt 的 actual
保留量含同一 witness，返回缓存只另计 `2048+128E` 元数据，E 为其原输入 observation 数。
未完成投影仍保留其真实元数据；完成投影的元数据必须精确对账。Coherent 前的真实 body 由完整返回量
减去该 child 的 actual 保留量恢复，不把后加证明倒填进之前的 membership 前缀。
两个值均在不可变 Frame 构造时计算并缓存，回读及 replace 从真实字段重新计算，不能由报告注入。
这些顺序核验继续使用原每 Frame metadata、coherent 规划与已预付的完整账本核验界。
完整请求、失败费用及较高历史／实际启动峰值仍保存在原 work。后续全图 membership
前缀绑定实际仍活 body；collection 的 `live_retained_byte_bound` 继续加入原 solver 返回量，不能清除
原始失败、已执行工作或较高历史峰值。
完整登记及完整 collection 的全部请求均已准入并启动，`started_peak_temporary_byte_bound` 必须等于
其计划峰；未执行的拒绝请求继续区分两者，不能通过少报已启动峰值获得后续额度。
原始 trace 分区互不重复，全部局部 tracking 以原峰数和原 lattice 数预规划；先核验整批 runs、内存，
再拟合与求解。原 `3R` 稳健与 `2R` 物理拟合池在逐照片整批中按同角色累计，不把 512 run 上限误作
拟合次数。`NativeMembershipFitPrefix` 只记录本 scope／ordinal 之前已完成照片的两角色 R、稳健与
物理拟合消耗；每个前缀均要求 `fits≤3ΣR`、`constrained≤2ΣR`，且每个已登记 run 至少支付一次
稳健拟合。本张只使用前序同角色剩余量，不借其它角色、后续照片或全图额度。全部新增不同并集先
整批预检，每份保守同时扣除两类额度；即使实际没有执行物理 fallback，也不返还该项保守消耗。
Receipt、两角色 budget、membership 资源准入及实际 Frame 顺序精确绑定同一前缀；不完整搜索或
资源失败只可终止，不能给后续照片提供额度。新增固定前缀元数据由原 header 预留覆盖；回读与
checkpoint 的额外顺序校验分别计入原完整核验工作池。全图 factory、prepared lane 与报告回读明确
拒绝这种 native 前缀，独立全图 registration 仍执行本人原 `3R/2R`，不改变全图角色或输出权限。
所有已启动失败工作保持，规划峰值与实际启动峰值分开记录；未准入阶段不冒充已发生内存。
照片登记先行时，全图 receipt 的初值严格等于 `4096−照片实际 visits`，保留前缀等于实际已登记照片的
存储上界及尚存 scope 元数据；没有早期阶段则仍从 4096／0 开始。早期预检另按原始全图 families、atoms、
raw 与完整 visit 上限预留后来 membership 的全部工作／返回存储，包含可选 identity index 的保守量。
预留量只用于准入，不伪装成已发生内存；随后粗测关联、密集连续性和照片支撑均扣除仍存的照片登记量。
最终 collection 的预算绑定实际全图工作，轻量 `registration_checkpoint` 保存此前登记时的预算与工作。
已登记的范围与失败由同一 checkpoint 进入后续核验。校准 Grid 使用相同登记、预算和回读入口，
以全图 Cross 前通过同一范围编译规则的 phase 为父项。早期几何检查至多编译一次完整照片范围，
临时区间在登记前释放。逐照片登记复用原测量，失败与已消耗工作继续计入全程。未触发早期登记的请求按
后续剩余额度准入。普通与开发报告回放实际费用、完整 Grid 范围和原始逐照片集合，schema 为 196。
当逐照片正式 AP 组完全为空、原 membership／投影覆盖均已完成时，该 scope 可复用全图 Common
已有的完整 enclosing support 集合准入。共享 owner `template_cross_output_membership.py` 核对原
`support_output_eligible`、全部 support pair／fit 一一对应、原上限与 conditional 依赖；局部入口比全图
更严格，任何非空正式 AP 组均不进入该补全。全部原支撑仍须各自通过同 scope／原 coarse 身份、
完整方向、H、纵向投影及后续每成员窗口预算，不能发布成功前缀。原 retained AP 诊断、失败和工作
保留，不将其标记物理反证或升级坐标；best 不在输出成员中只适用于上述完整 support-only 集合。
全图原登记未完成时，全图 Common 仍拒绝；局部证明不改写全图 membership 状态。此项不重跑
registration／Cross、不添加拟合、像素、成员额度或资源池；后续新增物化继续使用原整批预留。
逐照片 Cross 在 assessment 前为所有可能 TOP×BOTTOM 尝试预留独立方向证明费用，失败 pair 同样计入，
不能按成功 candidate 数收费。单 pair 的一次构造／至多两次父重放界为 `1024+128(V+R)+8I` 次 metadata
访问，V／R 包含原始及有效顶点／raw，I 为全部身份字符数；完整有界构造、成员校验及后续 fit 副本共按
64 份该界预留。按每侧权重与另一侧数量相乘求和，不构造笛卡尔证明集或 lazy joint。
`native_direction_proof_visit_bound` 加入原 `planning_visit_bound`，旧登记 checkpoint 为零；它不是 `128N`
像素池。原 solver 每候选存储界另加 4096 bytes，整批再预留 `16384+4×最长ID字符数` bytes scratch，
沿用同一 retained／峰值与源内存 cap。未通过内存预检仍保留计划，父校验和报告从完整原绑定重算费用，
不新增 pool、扩大 pairs／fits 上限或把尚未执行的证明计作成功。
空间域构造前按全部原生顶点及角色数预规划访问与存储；有序链界的双次扫描为
`O(native×roles²)`，新增区间只保留 `O(roles)`。成功 body 共用一次，失败访问也保留；
`domain_proof_visit_bound`／`domain_proof_retained_byte_bound` 随原事实重放，不因无可用 scope 而消失。
窗口物化前另预留完整成员、原始 trace、逐照片预算和投影存储。原生 H 的同 trace 投影在启动前按
`events×(8+joint vertices)` 预留访问，events 上界包括两端、成员 reference 和全部有效 raw；每成员另
保留一份高度保护区间。存储按成员、线族、raw 索引和事件的 `O(M+N+V)` 计算；未通过内存
预检不测量，已启动但未取得校准的工作仍保留。全部仍在原 `10N+32 MiB` 内。
独立输出尺寸由 `native_photo_frame_output_size_bounds` 对完整 batch 单独预留：包含全部登记 observation／
raw 索引、全部成员 trace／联合顶点及同 reference 高度访问；不只计最终 donor。连接顶点沿用原始
顶点与 constraint trace 的保守上界，规划不构造 lazy 联合域。`native_output_size_measurement_*` 保存访问
与保留字节，`native_output_size_pair_evaluation_count` 记录已测独立边对，donor 不足而无 proof 时也保持
实际次数。已启动失败的整批计划、成功 sizing source 和全部成员存储进入同一 source 峰值；不新增资源池、
像素查询、Cross 拟合、候选组合或尺寸试探。
部分角色物理投影另由 `native_photo_frame_partial_projection_bounds` 按完整 batch 预留；已有 H 或
多 lane 不跳过该项。设每 scope 有 P 份原 partial fact，U 为它们的 trace 与原始／连接顶点数量上界，
C 为成员 Cross 的完整 raw 与原始／有效顶点数量上界，每成员预留 `128P(64+U+C)` 次访问，
`2048P+256(U+C)` bytes，并加完整 scope／角色扫描、4096 次固定访问和 16384 bytes 固定存储。
连接顶点使用 `V_original+2N_constraint` 上界，不为规划构造新的联合域。无 partial 时两项为 0。
`native_partial_projection_visit_bound`／`native_partial_projection_retained_byte_bound` 由 Plan 和 Common
工作分别保存并按原完整账本重算，存储只计一次；H 提前失败仍保留完整计划。原
`partial_role_evaluation_count` 继续只记录实际调用次数，不能代替访问预留；global Common 两项均为 0。
普通及开发报告由 Common proof 独占成功集合；无 Common 时保存完整失败 collection，另存轻量输出
attempt 工作，避免再复制成员证明。开发回读从原 query/raw、角色事实及原 canonical outer 重建全部
registration、竞争、source H、共同窗口、预算和实际工作，恢复真实物理 key 对应的运行内 ID 后逐项比较。
早期登记最终未进入逐照片 collection 时，报告单独保存 `photo_frame_registration_stage`；已进入则由
checkpoint 与原登记 body 共同拥有，禁止重复或遗漏。开发回读按原实际顺序重放登记与后续 assessment，
全图 membership 初值必须来自该先行账本，即使全图 scopes 为空也不能跳过父级核验。

每次 development receipt 保存实际计数和编译上界：

```text
registered queries / pixels
separator lattice hypotheses
phase hypotheses / lookups / bindings / fit passes
phase candidate authority evaluations / terminal outcomes / role checks
phase candidate projection evaluations / successes / dropped bindings
selected late-binding projection evaluations / dropped bindings / Grid solves
local adjacency evaluations
cross runs / fits
placement / boundary / content evaluations
retained placement projections / output-footprint evaluations
retained proposal budget evaluations / placement feature values
probability candidates / features / OOD evaluations（仅在第 9.2 节获准启用后）
domain pixels / peak temporary bytes
```

Canonical 部分最多保留两份 placement；primary 复用已有 lattice authority，runner 最多追加一次只读的
direct-role 与 global-lattice 评估。正交 Cross runner 与有条件 Cross 提案各最多增加一份 placement，
复用 primary 的 phase 与 lattice authority。不新增像素 query 或 phase 搜索；至多四份提案的全部 footprint projection、
物化和 output evaluation 由同一 receipt 逐次计数。
独立 phase Review 使用自己的 receipt：既有 projection record 数 M、角色数 R 的原生分类工作为 O(MR)，
每条记录只进入一种依据、至多四个角色类；分类、比较、完整身份去重分别计数。保留状态与临时索引
为 O(12R)，same-template carry 每类
最多比较 prior/current 两份。每份解释最多一次 Cross 调用，沿用原 4096-fit 上限；compose/projection
各最多一次，extreme evaluations 不超过 `130F + 64`，output/budget 各不超过 F，placement 特征为 30 项。
源截断分类同为 O(MR)，保留的诊断仍至多六份；暂存首选／备选及索引为 O(12R)，每条至多两个类成员，
逐类比较及补位排名合计至多四倍类成员数，carry 至多 `78(M−1)` 次比较，完整去重至多 `51(2M−1)` 次。
拓扑序列比较至多访问 R 项；新增临时量进入原 source 上限，不扩大像素、候选、拟合或六份输出容量。
原 rank 重算与全部事实检查单独计数。原生十二类 carry 至多
`12(M−1)` 次，完整去重至多 `66(2M−1)` 次；固定重拟合至多十二次，每次
`_fit_seed` 一次、内部 matching 至多四轮，重建既有 observations/pairs 与完整反证的工作及 O(N+P+R)
临时量保存独立 receipt。完整解释的 Cross/compose/projection 各至多三十次；分类工作只记录一次，
各构建单独保存 receipt。峰值还计入前序完整提案与重拟合的保留结构。
投影原输入选择只借用既有完整账本。S 为 scope 数（至多六）、M 为当前 template 已完成 projection 的
实际成员数、R 为角色数、E 为已完成 Review 数、D 为剩余位置允许的原输入数（至多二）。先按长度
规划 M，再单次分类成员；scope 访问为 `2S`，成员访问为 M，原 fact 访问至多 MR。每次既有 raw rank
都单独计数，并记录其完整 R 次 role 访问；临时 support-location set／排序序列包含在空间上界中。
新 diagnostic 构造至多 M 次，构造验证的 fact 访问另计；完整 fit/projection 比较至多
`(D+2)M+DE` 次，排名比较至多 D 倍 rank 调用。失败、被替换及已物化输入的费用全部保留，不计入
producer 的 projection evaluation 或既有 retention 扫描数。
固定选择列表及 rank scratch 在构造前按 `2048+(D+1)(512+128R)+256+64R+64E` bytes 预留；
原成员不复制，原输入 retention 另计 `1024+K(512+128R)` bytes，K 是最终新增诊断数。E 至多三十、
D 至多二时，新选择临时上界不超过原 native 分类已释放的临时 allowance。新增 retained 与选择峰值
仍完整进入 portfolio，再进入既有 source 上限和 complete 验证的剩余额度；全部 Review 总量维持三十。
没有新像素、query、注册或搜索组合。独立失败与工作量不写回 canonical receipt；
临时内存仍受同一 source 总上限约束。
两个已有 phase fit 的 local completion 各记录一次 `H × R` lookup 和实际新增 binding，第二次消耗一份
既有 fit-pass 预算；晚期弱线 projection/nominal solve 按各候选实际调用计数，不扩大 6-pass 上限。
完整宽度区间索引复用原候选集合，每个 observation 至多属于一份 role；intrinsic 与完整视图合计
索引至多 `2H` 项、执行至多 `2H+2R` 次查询。每份索引分别排序 minimum／maximum，并用两个
前缀 identity 和的差只恢复恰好一份相容成员；嵌套区间及同位置的不同 identity 均保留，不枚举
START×END 组合。N 项索引在读值及归一化前预留 `1024+512N` bytes；同阶段已有 metadata 另计
`4096+256H+2048R+64HR` bytes，合计继续受原 32 MiB allowance 约束。令 `L=max(1,H.bit_length())`，
单次局部处理的新增逻辑工作上界为 `256R+32HL+(2H+2R)(16+4L)`。每格至多构造两次索引，
固定费用各 128，余下 256 供一次共同测线核对。两条边各有 A、B 个测线坐标时预检 `4+2(A+B)`，
以短侧至多 63 项建集合、遍历另一侧，索引释放后预留 4096 字节。工作或空间不足则不补这对边，
不截取前缀，工作计入本格预留范围。实际构造、查询与共同测线核对的工作上界之和
保存在 `local_width_interval_index_work_bound`，失败或未补出边界也保留。普通 phase receipt 汇总
该字段和实际峰值；完整历史成员在同一六百万工作池中先预留再执行，不增加原 cap。
完整成员账本的记录不重新生成 seed 或拟合；每作用域 `M ≤ H × max(6,R)`，最多沿用六个 producer pass，
保留量为 O(ΣMR)。全部作用域的固定分组账本费用 `3ΣM + 2S` 在首个成员执行前占用原工作池，
S 为作用域数；成员只能使用扣除该费用后的余额。不能先用满工作池，再追加必须保存的完整账本费用。
完整集合条件验证不新增像素、query、phase seed 或离散搜索。每成员至多一次
原生补边、晚期 projection、已登记关系传播、W、Cross、compose 和 envelope projection，沿用各 owner 的数值上限；
逐照片条件输出的 source-local preparation 至多保存一份成功原生 domain 输入／结果、每照片一份完整
Cross numeric input／结果；不缓存输出资格、历史 key、窗口或预算。查询和失败比较同样计费，容量与 source
同时存活引用先预留；完整输入相等才命中，不跨 source 或依赖 Python 对象共享。
`template_member_numeric_work.py` 将字段、tuple 项和标量比较定义为稳定逻辑事件；JSON 回放与 run-local
双射改名不因对象 sharing 或派生编号字数改变费用。每次实际 native-direction verifier 入口按原
`independent_native_cross_direction_bounds` 先收费，沿用其 raw／vertex／ID 字符合同，不重新支付全部
potential pairs 的已完成源测量，也不把已执行重放记成免费。
`template_cross_numeric_work.py` 在编译 input、重建 H 权限、核验完整数值结果和重新包装 collection 前
分别预留原构造器的全部账本扫描。完整值比较包含所有 `compare` 字段，连规划遍历本身也先计费；
成员去重仅用完整相等必需的身份字段分桶，碰撞仍比较全部 fit，权限和方向检查不因命中而省略。
临时索引／排序存储按完整冻结输入长度在创建前检查剩余内存；source memo 的 tuple 引用按原共享
solver observation 上限预留，原始几何继续借用父项。Native result 的变长头部在 context 前收费，
后续失败也不免费输出测量前缀。方向重放和输出计划都使用同一剩余内存，独立 context 的存储先扣除。
H／partial／native-size 沿用原 forecast；compose、projection、原生保护、polygon／coverage／共同预算与
完整 DTO 账本按 `template_photo_frame_output_work.py` 的具名循环上界分阶段预留。Projection 前保留原
`130K+64` 极值及状态构造界；原生输出前使用已经冻结的实际 joint-state 数，不用一个有利状态替代完整域。
预算不足在对应 body 前停止，保留收费和失败，不暴露部分成功输出；所有费用仍进入原六百万历史工作池。
单独记录 role lookup/binding、已登记事实检查逻辑上界、邻接／trace 检查、Cross 新增 local fit/event、
数值 fit、projection extreme、output/budget。六个 pass 的独立验证合计上限为 `6 × 1,000,000` 逻辑工作单位。
成员的 `registered_fact_check_bound` 每遍按本人原生边、分隔带、外侧材料、Contact、Overlap、角色、
查询数及两倍原查询测线行数预留。两遍覆盖测线与归属区间，早期快照使用其原登记查询子集。
原峰读取及局部 Cross 查询由实行测量的阶段计费。报告 schema 243 重放实际成员的费用和剩余额度。
晚期 projection 与关系传播分别按当前剩余额度预留 `4R(H + S + R) + 128` 的逻辑工作上界，H／S 为原 edge／separator 数；
每阶段每成员最多调用一次固定映射 projection，最多一次 direct fit 或一次 nominal Grid solve。实际调用及 Grid
求解成功在原求解入口计数，不能从最终 projection verdict 推断；可行求解仍可能被身份守卫拒绝。
额外临时上界为 `4096 + 1024(H + S + R)`，保留输入／输出状态另计 `8192 + 2048R`，并入同一 source 内存；
三层 projection 反证合并另在前置检查中预留至多 `3R` 扫描，实际记录条数加入原已登记事实检查上界；
后续权限账本重建不得覆盖该费用，不增加拟合、查询或原工作池上限。
达到工作上限时保留全部具名成员和 typed 工作缺口，不运行该 refit，也不以先完成的成员代替全集。
实际 native／Grid 关联每成员只编译一份联合系统，每 normal 关系至多两次 LP；同一系统、完全相同
线性目标的两个极值在该成员内复用，至多保留 `count - 1` 项，返回即释放，不缓存权限或跨成员结果。
未获权的端点只保留来源和未评估状态，不运行 LP。求解前预留 `128 + 32R(R + 10)` 逻辑工作与
`8192 + 512R(R + 10)` 临时字节，实际 LP 调用另计；关联账本保留量按 `4096 + 2048R` 计入 source。
历史成员仅在变量、约束行和求解次数均为零、W 与全局格点均未获支持时，结算时扣除未构造矩阵的
`32R²`，保留输入、锚点、每个端点与指纹检查费用。已获支持的身份核对仍须按完整上界计费。
同一次投影共用本次的角色索引、格点和 W 身份核对结果，重放仍从各自输入重新核对。证明构造时按
成员自身的准入和联合系统复算结算额，预检、内存上限、所有已执行的工作和独立资格要求保持。
原始／当前准入核验、几何摘要及越界角色记录按 `20R` 工作与 `2048 + 512R` 字节预留，使用原 holder／source owner，完整模型
坐标不截断；以上均消费原 600 万全集工作与原 source 内存上限，不新开资源池。
成员反证归约预留至多 `R + 1` 项检查和 `256 + 32R` 字节；全集与 scope 分区构建按 `3M + 2S` 工作
及每记录 384 字节保留量计入同一共同证明，分区存储在成员重建前预留；M／S 为完整记录／作用域数。
反证不会减少已消耗的成员重建工作。
完整集合及各 producer scope 的独立尺寸检查先编译原生 pair、H 和条件尺寸核验的逻辑上界并预留工作与内存，
再执行重建；已超界时只保留全部具名成员和 typed unavailable，不继续尺寸重建。成员关联表、共享 pair 和各
scope 的窗口保留量一起计入同一 source 内存。共同窗口另外计入各 slot 的成员预算与凸包排序逻辑上界，最多消费 4096 个完整成员；
每次成员构建前按 source 临时内存预算预留当前上限，并计入已有独立 Review 的保留量。
达到上限则全集证明失效，余下成员显式记录工作缺口；已完成前缀不能用于共同批准。
峰值计入全部账本、保留成员、已有独立 Review 和当前临时构建；它是逻辑工作量，不能替代 RSS 实测。

任何上界不足都显式产生 `producer_bound_exceeded`，不得 silent first-N。
原生二维纹理在旧 baseline 数组释放后消费已登记窗口，不增加顶层 query intent；TOP／BOTTOM 与
Sequence anchor window 都使用完整原峰账本，窗口数各不超过原完成坐标数的两倍。
Cross 整组先完成，再处理 Sequence；原注册和返回顺序保持。每组全部窗口先与已有 coarse、
precision 像素及已完成兄弟组的来源访问和保留量共同预检；未请求的 exterior 实际费用为零。任一工作或内存超界，本组整批不可用，
不读取有利前缀，也不撤销先前组的已完成事实。
单窗轴向高度 `h = 2(window+gap)+3`、切向宽度 `w = 2radius+1`；仅原始纹理的独立核源通道与相邻像素
访问上界为 `3hw + 4[h(w-1)+(h-1)w] + 8h + 4window`。仅原始纹理组复用时，同一连续矩形并集使用该组最大
原核高度 H 分块，每块最多 H 行、相邻块共享一行；总访问按每块的
`3hw + 4[h(w-1)+(h-1)w] + 8h` 加全部原窗口的 `4window` 计算。块像素访问不超过原逐窗口上界；
每个跨块窗口另计其 Q 个响应值拼接的 `2Q` 次读写，重复窗口逐次计费，不从原窗口并集外读取像素。
块 scratch 上界 `32Hw+64H`，另计最多一块旧响应和一份拼接响应的
`16(H-1)` bytes；不与已释放的 baseline 缓冲相加。每个适用 query 有 n 个原峰时，完整规划预留
`64 + 256n + 32n × max(1,bit_length(n))` 次访问，覆盖排序键、比较、完整分组与原计划构造。
每组 N 个原峰、G 个适用 query 的完整计划／结果预留 `448N+64G` bytes，其中完成核的 query／结果
按三十二个 8-byte 数值或引用槽保留 `256N` bytes；其余覆盖排序键、索引、分段及输出引用。
长度预检在全部峰计划分配前完成；通过后即保留规划费用，后续失败不免除。
请求连贯纹理的组优先复用完整连续原窗口并集，块高 H 受上述 int64 前缀面积上界限制；
stride 为 `H-K`，至少容纳原最长 query 的 `h-1` 个原始响应，保证每 query 至多消费两块。
原始响应的重叠尾部按同一 stride 分配，不能重复拼接。原始和连贯两份响应分别按实际完整切片拼接，
重复 query 各自计费；两侧均值分别另计 `4window` 和 `4(window-2gap)` 次访问。
每块连贯分支另按原固定转换、范围与往返验证、两轴前缀及窗口差分、一次有效和除法、float32 转换
和最终差分逐数组计费，唯一数值上界由 `native_coherent_texture.py` 的 resource helper 给出。
峰值包含父 luma、保留的原始响应、转换比较 mask、当前前缀／有效和与最多旧块、当前拼接两份响应；
不把已释放缓冲与新阶段相加。几何不适用者仍保留明确 unavailable 结果。原像素、工作和内存上限保持，
所有组先作数值域和资源预检；不允许先读可用前缀再拒绝后续超界核。
核及响应 scratch 取本组最大值；兄弟组保留量、当前完整 metadata 与 scratch 同时相加，不另开资源池。
Coverage 保存登记／完成窗口数、原生像素、metadata 访问与整批超界状态；统一工作 owner 将原生保留量和
访问传至后续关联、连续性、尺寸及输出。每个已登记 query 的核参数共享一次编译，冻结的批计划复用自己的
数值域、访问量与峰值。校验按原 query、源尺寸和每个峰位置核对全部已有窗口，再从同一完整窗口集复算
计数及 Cross→Sequence 同存前缀，
不接受移动核、遗漏窗口、删减规划费用或仅够单 query 的内存。此逻辑数值／索引账不代表 Python heap 或 RSS。
失败批次清空原 raw 引用后，回放须从完整 source capture 和原登记峰数恢复释放前的引用保留量，再判定
原始长度准入；不能用清空后的较小内存或被删除的规划费用重写已经发生的工作。

逐照片 Cross 的混合与两份同极性追踪共用原局部 raw。对单侧 P 个原点、T 条局部 trace，工作预留为
`3(P²+PT) + 256P²L + 512P(T+1)² + 512(P+T+1)L`，其中 `L=max(1,bit_length(P))`。
P²L 覆盖最近邻候选列表排序；同极性分区的各 track 长 k≤T、点数总和≤P，最多 4k 个最大覆盖候选，
其完整物理裁剪总工作为 O(PT²)，不新增拟合器或 LP。原 fitter／family 的调用和存储继续另行计费。
每张照片含两侧的总原点 R、总 trace 数 U 时，追踪存储预留为
`65536+12288R+384RU+1536U` bytes，另计原 view 的 `65536+128R+128U` bytes。
所有照片的这些预留相加，先与已有 source、域证明和后续全局搜索预留共同核验，再开始第一张照片的
追踪；不能只保留最大单张照片的 allowance。相同完整计数由报告回放，未通过预检不暴露成功前缀。

原生 Cross 截距投影的实际构造次数 C 与原 joint 顶点访问数 V 由 registration owner 单独记录，
逻辑工作为 `64C+16V`，不混入像素访问或拟合次数。初始登记、membership 新并集与 local refinement
均沿用该记录；local 结果后来失败或与已有 identity 重复，也保留已经执行的费用。逐照片登记和
checkpoint 指向同一批事实，不重复收费。每次投影只增加一个位置区间及至多 V 项临时数值，仍在
原有逐行登记存储预留内；它不增加查询、候选数、拟合或 membership 上限。
初始登记先按原 identity 保持原有最后值，再投影一次；普通报告及开发报告从这些原观察和每份
local scope 独立复算 C/V，不能直接信任记录值，也不能合并重复或失败 scope 来减少费用。
历史成员在调用 local 重建前，先按原 binding 数预留筛查费用，每份原 binding 计一单位。
原角色已获权、无条件 family、完整方向存在且有独立空间支撑的 binding 进入原 local anchor 筛选，
这些 binding 两侧数量 A 与对侧 query trace 数 T 决定投影预留
`Σ A_side × [64+16(4+2T_opposite)]`；每个 anchor 至多构造一次，原直线域顶点不超过 `4+2T`。
同批筛查结果直接交给原 local anchor 生成器，继续核对纵向覆盖和独立对侧闭合，原两侧全集仍用于对侧判断。
实际筛查费用与投影费用分别记录，预检失败时保留已完成的筛查。
成员按相对共享 base 的实际投影增量 `Δ(64C+16V)` 支付投影费用，后续照片支撑扣除筛查和已执行的局部工作；
不能向每个成员重复收费 base，也不能因为构造结果不可用而删除已发生的投影费用。
局部登记返回后立即保存该次投影、拟合、事件、scope 和 trace 工作；后续边界或 Cross 检查失败，
同一次已完成的工作仍由成员记录保留。

像素工作上限为
`128 × source_pixels`，峰值临时内存上限为 `10 × source_pixels + 32 MiB`。不得恢复通用 DP、
beam、未校准的第二套 Grid/phase vote 搜索、候选笛卡尔积、完整链 materialization/cache、逐帧尺寸、
candidate-dependent query 或 content-driven placement；概率层也只能消费已经生成且硬合法的有界候选。

Sequence 原生追踪另按原始极性 `-1`、`+1` 各编译一次完整视图，复用全部原登记窗口、trace lattice、
测点、连接走廊和强度门槛；零极性点显式留在原始全集账本。原混合追踪、合并后的 native 测量及完整
保护全部保留，新视图不进入旧 family merge。原 region 已含相同测点，或一份已有合法物理 native
完整包含该测点集合时，仅登记其具名见证；不追加更弱的重复测量。其它新 region 必须完整跨越三区、
全部原点均达到原强度门槛、背景方向一致、沿原 lattice 连续且完整物理直线域非空，才运行原 native
数值 owner。每 region 至多请求原 kernel 两次，保留实际调用与全部失败；数值结果改变 raw 成员或缺少
物理域时不得据已成功前缀自动批准。Profile 的 trace 仍精确等于实际 run 支持的并集，完整查询 lattice 另存证明。

该视图先按全部输入整批预检并计费。P／Q／T 为全部原点、query、trace 数，K 为原完整索引窗口内的
连接机会数；规划上界为 `128+512(P+Q+T)max(1,bit_length(P))`。每 query 的 metadata 上界另含
`256K max(1,bit_length(P))+512P(T+1)²+512(P+T+1)max(1,bit_length(P))`，原 region 的完整扫描
另计。数值阶段按每份完整 n 点 region 预留
`4096+2(E+1)(1024+256n)+1024n²`，E 为原稳健拟合评估上限；不得按缓存命中或最后成功点数免除
预留。完整 source 相关性分组另计 `128+32L max(1,bit_length(L))`，L 为全部 native 数及 raw 引用数。
规划、淘汰、失败、数值与分组费用进入原 `128N`；完整元数据、baseline 快照、数值 scratch 和相关性
保留量与既有输入共同进入原 `10N+32 MiB`，任何超界均撤销新增输出，保留已发生的费用和原测量。
后续 connection、source W、association、continuity 与 Frame 输出使用扣除本阶段后的同一剩余资源。

完整原始相关性分组后，连贯角色 projection 的长度规划与两次完整重放共用同一 Sequence 池。
P 为原点数、E 为完整 native 数、R 为原始引用总数、T 为原 lattice 数，单次上界为
`256+128(P+E+R+T)max(1,bit_length(P))+128T²+128ET max(1,bit_length(T))`；范围检查计入单次界，构造与 typed 核验各一次，另计两次
`64+16E` 的长度规划。新增保留为 `4096E`，当前 scratch 为 `4096+128P+4096E+256T` bytes，
与原有保留、输入和全阶段历史峰共同核验。普通与开发报告均保存完整 projection 和独立费用，不从
新增角色数量、重复方向或空新增结果撤销已经执行的完整访问。

Cross 连贯角色使用同一个原 source `128N` 池。长度规划费为 `256+128(E+C+2)`，E／C 为原
完整 observation／binding 数。读取 parent 引用数前，先检查长度规划的 `2048+128E` 保留量和
`4096+256E` scratch；规划已执行但投影不能启动时，完整 ID 账本、实际规划费用与该阶段峰值继续保留。
对原 TOP、BOTTOM 各自的 P／E／R／T，采用上文单次 projection
界 B；构造和 typed 重放合计 `2ΣB+1024ΣP+256C`。新保留预检为
`2048+4224E+1024ΣR+512Σ(E×T)`，scratch 为 `8192+1024ΣP+512ΣR+1024E+512ΣT` bytes。
实际保留使用完整输入 ID 账本和成功证明的全部标量；未通过观察不免除已发生费用。全源费用进入
`TemplateMeasurementWorkReceipt.coherent_cross_role_work`；投影使用 source W 后的余额，后续关联和连续性扣除它；
峰值另保留该阶段全部原输入和临时量，不能用之后释放的较小输入重写预检。

逐照片整批先支付完整长度预检，再在第一个新增证明前预留全部 scope 的投影、保留量和最大 scratch。
该预检本身另计一次长度规划，成功后每份证明继续记录自己实际发生的完整规划与投影费。后加证明
不改写早先 membership 的内存前缀；其存活量进入后续 solver 和输出，失败仍保留已发生费用。
早期费用进入 `photo_frame_cross_role_value_visit_bound`，晚期新建登记及后续尺寸测量使用扣除后的
同一 source 余额。纯 checkpoint 复用不重新投影或重复计费；尚未登记的 Grid 范围完成只收实际新增
阶段。原始登记、历史重放、像素、逻辑数值、拟合和各自预算继续分别记账，不相互抵免费用。

共享原始 transition ID 的 native 仅用连通相关性组避免独立 rank 重计，不合并或相交其物理域、不删除
竞争，也不授予坐标、角色或照片序号。该组与每次 phase 原 separator component 合成证据组身份；
`binding_group_id` 则单独保留原 observation／material 绑定身份。Required seed、可选匹配、局部 W
配对和 Overlap 的物理同组守卫只使用该原身份，不能凭相关性拒绝其它角色上仍合法的不同原生边。
完整相关类另保存全部原物理组及材料别名；二材料 phase 闭合比较这些成员，不能按类的代表名把共享
材料误认成独立锚点。Pitch lattice 的材料位置也按原 raw 类合并独立计数；中心不相交的相关组不提供
新的独立校准位置，原材料记录及物理几何仍保留。
原材料具有多个名称时，同样编译完整成员；只有单名材料且没有 raw 相关性时沿用零费用快速路径。
弱线的 direct 准入仍只查询原 separator 映射。Contact 的物理身份继续是同一 observation，两个角色
必须具有相同相关性组和完全相同原测量；相关性组名称不充当物理边身份。每次实际 phase 分组构造按
`128+24L max(1,bit_length(L))` 计费，L 为原观察与完整材料别名数；构造前将 `512+768L` bytes 与原 fact metadata 一起核验
32 MiB allowance。完整成员内的 miss、早退和关系重传播均进入原六百万池；显式准备对象的命中不
重复计费，满额后实际 miss 仍计费。Review intrinsic 单次 refit 在自己的原 recipe 中保留同一费用与
前置存储检查。以上不增加 phase、Cross、LP 或保留成员的上限。

普通与开发报告保存同一原生视图证明及工作：完整原 query／normalization baseline、旧 region/profile、
原 native 快照、全部正负分区、零点、失败和相关性身份。专用 validator 恢复物理 key 后完整重放，
开发报告再绑定真实 lane、原查询和执行前资源；最终 native 全集只允许既有 aggregate 标记和后置
connection，原几何及 raw 不得丢失或替换。视图超界阻断 producer；完整数值资格不足仍阻断自动批准，
不伪装成已完成的独立证据。

原峰来源沿用上述资源池。完整信号摘要按每条 Q 个坐标预留 `5Q+32` 次值访问，每份峰组捕获按
查询坐标数预留 `256Q+32`，覆盖捕获、typed query／替换检查与最终来源对账，包含最终丢弃的组；
source／group／reference 保留量分别按 `1024`、
`2048+256(U+P)`、`512` bytes 计入，U／P 为该组可靠梯度坐标数／候选峰数。固定捕获开销为 1024 bytes。
每个候选的引用在组捕获时已共同预留，包括 secondary 候选；新增保留的实际引用计入原 retained bytes，
不能凭既有预留免除实际保留量或扩大后续剩余池。
累计来源保留量与尚在使用的 baseline 数组、原生纹理缓冲共同预检；新增值访问与既有像素工作之和
仍不得超过原 `128N`。关联每 lane 至多两条原 sharp track，不新增像素、拟合或 Cross 配额：令 L 为
精测点、来源组、可靠梯度坐标、全部登记／family／原 atom raw 及各 maximal union raw 上界的合计，
M 为单条登记线的最大点数，预留 `4096+128L+64(M+8)²` 次逻辑访问和
`8192+256L+2048M` bytes 临时／保留上界；超界不生成证明前缀，长度预检本身计 4096 次。
普通报告保存成功关联、完整 base 竞争输入及实际消费的同状态约束；开发报告再与原 field、
baseline、query view、逐峰来源和粗轨 raw 账本重放，并独立对账新增工作及共同资源上限。
精测前先按完整登记查询预检来源值访问；无法容纳时不计算摘要或捕获来源组，原测量仍按自身预算
执行，并明确保留来源超界状态。尚未尝试组捕获时只计其 32 次固定预检，不凭预算失败前缀转授权限。
Cross 来源和原生纹理先按原合同完成，随后 Sequence 来源仅使用剩余共同资源；返回 query 顺序和完成
计数保持原登记。Sequence 先预留完整 baseline 摘要及全部窗口组访问，并以各 trace 的完整 scalar
构造上界之和保守预检 baseline／broad／可选 prefix 缓冲；超界时不计算新的来源摘要，原峰仍按原规则
产生。新增结构规划先按 baseline 每条 trace 32 次、每窗口 32 次预留；连固定预检都不能容纳时不扫描
来源域、不构造捕获器，明确保存 `peak_source_preflight_completed=false` 和来源超界状态。已完成规划
的 baseline 工作由 `peak_source_planning_value_visit_bound` 单独记账，即使没有计算摘要也不能清零；
窗口捕获失败仍计原 32 次预检。来源组保留量还须与实际 baseline 峰值同时核验。Cross 关联的来源组工作只遍历自身 coarse／
TOP／BOTTOM 输入，不把新增 Sequence 来源重复计入无关关联。所有来源仍计入同一 source 总池。
`NativeTraceBridgePlan` 冻结 `split_gradient_reversals`，相同归一化行可服务两类选择器；响应 mask、原峰
及完整物理区间分别保留。Cross 连续证明只接受原反向分峰规则，Sequence 单峰重放不取得 Cross 资格。
只有一个候选的连续原可信组沿完整半高峰走查一次，使用原可信组内的交集确定定位，继续拒绝在读区端点被截断的峰。
`record_peaks` 默认为 true；false 只表示完整信号阶段，保留每行全零峰 offsets，并要求峰与定位 payload
均为空。Cross 及 Sequence 原峰对应入口显式拒绝该阶段，不能把“未提峰”当成“提峰后没有候选”。
`record_gradient_tail` 使用严格 bool，默认 false；仅在明确请求时保存第四份 mask，positive／negative
AND 必须包含于该尾部支持中。完整信号包络策略必须同时声明不提峰、不保留数值缓存和记录尾部，
并独立完成第 6.1 节的全部证明；不能仅凭信号阶段完成取得正约束。
`retain_responses` 只允许用于信号阶段。`NativeTraceResponseCache` 是同次调用内的临时 owner，
按整个原 corridor 只复制 gradient／tone／texture z 与 signed gradient 四份 float64 行，不保留完整
baseline 数组的 view；坐标每 query 只复制一次。完整 kernel 和正常 registered／cross-height／coarse
调用者仍产生并消费两侧 tone／texture，不能全局删除这些背景统计或用 dummy 列填充。
`registered_transition_measurement.py` 的同一选峰循环产生 `TransitionPeakSelection`；常规入口另在同次
构造中填充真实两侧统计得到 `MeasuredTransitionPeak`，bridge 只编码自己实际消费的几何字段。
`TracePeakSignals` 只承载坐标及四路精确响应，不产生第二套选峰规则、阈值或归一化。
完整缓存先准入，全部行和坐标只读，且只能由同一个 signal batch 消费。精测 plan 只允许保留原查询
中的完整待证 span，不能改 source、轴、baseline、query、scale、坐标域、原 trace 或选择器。
报告不保存数值缓存；signal batch 保存缓存上界，精测 batch 以 `response_source_plans` 绑定完整来源。
回放逐行核对三份原 mask 和原 trace SHA，Cross 入口拒绝该复用上下文，不能借此获得另一类资格。
Sequence 单峰桥接另保留每峰已测 localization width，固定 8-byte 编码；原 Cross 64-byte 峰记录及
选择不变。附加编码、构造与访问在同一 bridge owner 的整批资源公式中预留和重放。
最坏峰数由既有选择器的完整容量确定：单峰规则每个非空 credible OR 连续组至多一个峰，两个组之间
至少隔一个 false 坐标，因此宽度 w 的一行至多 `ceil(w/2)` 个峰，包括触及两侧边缘的 singleton 组。
反向分峰继续按每坐标一个峰预留；不提峰的信号阶段峰容量为零。固定峰编码与定位宽度的保留量分别
按该容量的 128／16 bytes 计算；完整坐标扫描、mask、float64 响应缓存和 scratch 不按峰容量缩小。

Bridge 将读取前预留与完整测量后结算分开。`value_visit_bound=required_value_visit_bound` 继续保存
整批最坏预留 U，首像素前的 pixel／value 准入及最坏内存保持原合同；新增 `completed_value_visit_bound`
保存完成费用 W。令 C 为全部提峰坐标数、E 为选择器的整批最坏峰容量、P 为完整已编码峰数，
L／P_L 为其中采用单峰定位宽度的最坏／实际峰数，完成费用为
`W=U−384(E−P)−64(L−P_L)`。每坐标的完整扫描与 OR 支撑仍按 `320C`
计费，固定记录的编码、校验与访问按 `384P`，定位宽度按 `64P_L`；mask、来源 SHA、缓存、元数据、
preflight、guard 和完整物理证明费用均保持。只有完整 strip coverage、offsets、payload 和来源通过后
才结算；失败 batch 的 W 为 0，但已执行规划、preflight 与其它阶段继续独立收费。物理证明失败、
最终未被采用的峰同样全部计费，不能按成功父边或有利子集退款。后续共同池使用 W，不把尚未执行
测量的预期稀疏性用于准入。信号阶段不提峰，W 与 U 相同。
开发回放从原 coverage、Sequence 和 association 工作及未请求 exterior 的真实零前缀重建 Cross 之前的剩余 pixel／value
池与 `late_measurement_peak`，绑定原始三份 Cross 测量，依次重放 metadata、planning、proof 与原
bridge owner 的 U／内存准入；不能仅因最终 W 能容纳就接受成功 batch。字节对齐的原 packed mask
行直接复制准确 hex 片段，非对齐行仍按原 bit 次序重排，最终完整编码校验与费用上界均保留。

长轴连接先释放 baseline NumPy 数组，保留不可变测量账本。原峰保留量加上
`4096 + 1024(P+G+Q) + 4096(E+H)` bytes 作为持续输入界，P/G/Q/E/H 分别为全部测量点、来源组、
query、长轴观察数及 lane 短轴 extent。规划覆盖全部 eligible parent，临时索引和失败请求均计费；
密集测量先预留整个 batch 的最坏峰数、三份 mask、定位宽度与流式缓冲，再读取像素。证明阶段使用
完整 batch 的实际保留量预检全部父边证明；每个请求的解码数组由独立调用栈释放后才处理下一个，
全部已生成约束继续保留。规划、完整行读取、编码和证明消费原 source 剩余池；后续失败不清零已执行工作，
不允许有利前缀。历史 baseline 峰、连接阶段峰与后续 Cross 峰按实际存活阶段取最大值，连接证据的
持续保留量计入后续阶段，不能把已释放的流式峰重复叠加或漏计仍存活的账本。
完整原峰已被证明不在同一响应分量时，该父边立即保持 unavailable，不再解码无法改变该结果的
密集峰；已执行阶段的整批像素、mask、峰记录、全部父义务和原保守工作费用仍保留，不把失败当成边界或解释的物理反证。
两阶段由同一 bridge owner 分别核算 mask sites、实际提峰 sites 和定位 sites；最坏保留界也由其独占。
信号流式容量先扣除完整编码与完整响应缓存的上界。令 P/T/C 分别为缓存 query 数、密集行数、
corridor 坐标数，W 为各 query 宽度，缓存按 `8192+4096P+1024T+32C+4ΣW` bytes 预留。
精测容量扣除整批信号编码的最坏保留量，缓存与编码替换按阶段共同峰值计量：先重建只含待证行的
字典释放原容量，再逐行弹出数值并生成编码，字典容量在编码增长期间继续计入；当前行提峰 scratch
另行保留。未请求行、失败的全部缓存及完成后的缓存均释放，后续阶段只保留编码账本和证明。
最终 receipt 按实际存活的 signal/full 编码、响应缓存、规划、guard 与物理证明取阶段最大值。
实际信号、guard 和精测费用全部保留；信号失败只避免尚未执行的
精测，不回退已执行工作。报告从完整信号证据重建精测义务，不能只相信序列化的 guard 结果。
复制缓存按 `16C+512T` 次值访问计入，覆盖四字段读写、坐标比较与行元数据；消费或丢弃完整缓存另按
`4096+512T+128P` 计入结构工作。原三份 mask 构造按 `32C+96T`，精测复用原 packed 行、处理非字节
对齐起点并重新严格校验，按 `16C+96T`；精测不申报新的 pixel 工作，原完整提峰与定位费用保持。
Guard 与完整物理证明分别准入，不再把未执行的半平面裁剪重复计入 guard。每个实际请求的 corridor
坐标数为 Cq、原 plan 全部坐标数为 Dq、原 plan 行数为 Tq，guard 预留 `32Cq+Dq` 次逻辑访问：
包括 packed 解码、拼接、四邻接分量、选择及边界检查，并保守覆盖所触及完整 hex 的校验。
该逻辑访问口径不是 OpenCV 内部机器指令或内存读写计数。另加固定 4096，逐请求以
`128(Tall+P+Q+Ksource+Kbaseline+Lq+Rp)+16Tq·max(1,bit_length(Tq))` 覆盖全部 strip 选择与排序、
原来源、query 和 raw 查找；Tall 为全部 plan 行数，Q 为测量 query 数，Ksource/Kbaseline 为原 baseline
来源数／trace 数，Lq 为该 query 原 transition 数，Rp 为父边原点数。完整精测证明保留原组侧翼、峰竞争
和物理域裁剪费用，另为父域相容性计入每峰两项区间差值的值读取／比较，以及逐行原顶点投影；完整上界为
`4096+56C+Σ[128n(V+1)+64n(n+8)]`，V 是该 parent 原联合域顶点数，n 是其完整待证行数。
所有失败义务和原共同资源上限保持。

完整信号包络的第四份 mask 额外按每行 `2*ceil(W/8)` bytes hex 预留，值访问增加 `16C+64T`，
流式 scratch 每行增加 `16W`；编码、padding、AND 子集、存在标记及缓存复用上下文均须严格重放。
两策略规划先预留三次完整 bridge prepare 的 metadata 工作，不按像素结果选择策略；原峰策略完整
准入时始终优先。包络证明不执行原峰 guard 或精测，用一次完整 context 保留同一来源、连通、OR 组、
梯度尾部及整组相容性，上界为 `4096+64C+Σ[128n(V+1)+64n(n+8)]`，另加原 guard 的完整 hex／
来源／索引 metadata 费用（不重复其 `32C` 分量扫描）。每行额外的 localization 区间按 256 bytes
计入持续保留及证明峰值；完整信号账本、全部父义务、失败工作与原 persistent input 仍共同计量。
读取前无法容纳任何完整策略时维持 unavailable，不能先试部分父边；所有成功约束必须以相同策略和
冻结预算重放，报告中不得在两种 basis 之间改名借权。
首像素前始终按全部父边的必要 context、全部逐行检查与完整联合裁剪预留。完成结算仍计入所有已执行的
context、mask 与来源检查；只有完整 context 已失败、因此未启动的逐行证明不消费其预留。逐行阶段
一旦启动，即使随后组、尾部或联合域失败，也继续计其完整原上界，不按成功行、成功约束或有利前缀退款。
该结算由同一原始 context 重放，不能以完成费用替代读取前的最坏准入。

在原生连续桥接的已准入行块内，一次计算正负方向、组支持及可选梯度尾部掩码。只在需要提峰或
保留响应时逐行建立局部视图。原始行摘要、阈值、位置、位序与预算均保持。
原生连续桥接是原 TOP／BOTTOM intent 的有界子测量，至多两份 corridor plan、每份至多两个合并尾段，
不更改原 sparse query／trace 的完成计数。全部 plan 和整个 batch 的工作／内存在读取前共同预检；
不足时不测量有利前缀，新增证明保持 unavailable，原测量继续按自身合同核验。密集峰用固定 64-byte
记录、hex 与逐行 offset 保存，逐行解码；不同时保留全部 Python peak 对象。数值、编码及元数据均计入
原 source 总池，失败的结构预检也单独记账。
编码校验保持精确小写 hex、长度与末字节 padding 规则；正负 mask 不相交及其并集属于原 OR mask
使用 packed uint8 位运算核对全部字节，不展开整张位图，也不省略任何峰记录校验。额外 packed
缓冲仍包含在原 bridge 流式预留中，校验后立即释放。
连续性解码先严格校验完整原 hex，再只展开请求 trace 范围的准确 bit slice，保留非字节对齐的行首；
不能让外侧 streaming block 的未用行数组随 slice 存活，也不因只用部分行跳过原编码校验。

令共享 baseline 组的完整源行长度为 L、实际核可观察坐标数为 Q、合并行数为 N，pixel 上界为
`Σ N[L+Q(2radius+2)]`；完整行读取不能因 corridor 较窄而漏计。令全部 corridor 密集坐标数为 C、
行数为 T、原 trace 摘要数为 K，三份 mask、峰扫描、编码及摘要访问由测量 owner 单独计数；同一个
`validate_native_trace_bridge_batch` 从 plan 重建资源合同，不能在报告工具复制或缩小公式。
额外证明令 B／O／P／G 分别为 base binding／observation／原 TOP+BOTTOM transition／来源组总数，V 为最大原生域顶点数，
E 为进入原点规划的 parent 数：非条件 direct、外侧角色已获权、三区域、尚未 source-spanning 且有原生联合域。
E 在读取原峰前只按上述原资格确定；原峰、源域或连续性检查失败的请求仍计入，不能按最终成功数缩小预算。
G 包含不完整或未被选中的来源组，不按通过资格的组数缩小索引预算。
规划访问上界为 `4096+128(B+O+P+G)+16BO+16EP(V+2P+8)`；保留全部元数据扫描与 parent 查找，
仅由真实进入重循环的 E 承担原峰／域裁剪上界。规划临时上界为
`max(4096+64(B+O+G), 4096+256(EP+B+P+G))` bytes。
E 与组索引的 metadata 查找先按 `4096+128(B+O+P+G)+16BO` 次访问和 `4096+64(B+O+G)` bytes 预检；不足时
保存 `planning_metadata_completed=false`，不执行查找。已完成查找而原峰规划仍超界时，保留原输入和
已执行的 metadata 工作，`planning_completed=false`；不得把这段已执行工作清零。完整规划的临时界
同时覆盖上述 metadata 阶段。
来源组的 primitive ID 已由 typed measurement 构造及捕获预算计算并冻结；规划只复用 ID、组端点和完整性，
不重新扫描可靠梯度坐标或重复计算来源摘要。
没有满足已有资格 flags 的 parent 时不访问原峰账本；
开始规划后，原 raster run 不连通也保留为 unavailable 义务并计入工作。
每个实际待证 parent 的原点数加计划密集行数为 n，待证数为 J，证明预留
`4096+48C max(1,J)+Σ64n(n+8)` 次访问；保留量为 `4096+256Σ(support_raw_count+1)+Σ512n` bytes，
临时量再加 `20C+Σ128n` bytes，覆盖独立 OR mask 的解码与完整 flank 检查。规划、完整行像素、峰来源、结构预检、证明与原 coarse／
capture／association 工作共同受 `128N_source` 与 `10N_source+32 MiB` 约束；未请求的 exterior 实际费用为零。规划尚未完成时明确
保存 `planning_completed=false`，不能把空集合解释为没有缺口；任何失败均不生成批准前缀。
规划与后续测量／证明分阶段执行，报告的连续性峰值取 `max(规划临时量, 证明临时量+batch临时量)`，
不遗漏已释放的规划阶段，也不把它与后续阶段同时相加。

标量 sharp 与两个 broad 窗口只在同次调用内复用完全相同 values／differences 的累计和；不跨 query、
source 或灰度／原生 luma 保留缓存。每种尺度仍独立计算窗口、可观察域、统计、峰和完整区间。
两份 float64 prefix 共需 `16L+8` bytes；生产 caller 在原 source 内存池中，先连同现有保留量与完整 kernel
缓冲上界预留，容不下时不建缓存并执行同一原计算。共享不减少原 pixel 工作计数，不增加证据或权限。
统一 row 缓冲 owner 的形状上界为 `R(r,L,Q)=40rL+(168r+4)Q+56r`；标量 sharp 用一份 R，broad 用
三份 R 加 `256Q` 的归约／统计工作及 `3072` 的原 source receipt 保留／工作，另加实际启用的 prefix。
该上界覆盖返回存储量与构造临时量；registered caller 以 `Q=L` 保守预检，native coarse caller 另预留
同时存活的 luma／scratch／numeric／differences 和早先 trace。缓存释放后不进入返回存储；实际曾创建的
prefix 仍如实计入该次构造峰值，batch 的数组与资源公式保持。
提峰另以 `144Q` scratch 与实际保留数组取阶段峰值；sharp 的原构造界至少为 `212Q`，可覆盖返回
`68Q` 与上述 scratch，broad 原构造界更大。Registered baseline 在来源捕获前还预留所有窗口的
消费峰，跨高度 aggregate 额外包含自己的 `68Q` 返回数组，避免捕获器先占用后续提峰所需资源。
实际 receipt 同时覆盖 sharp、aggregate、broad 与 coarse 消费阶段，不把阶段最大值盲目相加。
密集行的 median／MAD 使用一份私有行连续缓冲；普通分区依次复用为原值副本、偏差和最终
响应，允许分区算法原地修改它。原测量、完整归一化域及每行统计值保持，未修改调用者的只读或
跨步输入；缓冲数少于原 row construction 预留，不增加像素、查询或资源池。
Canonical uint8 原图的绝对梯度严格为 `0..255` 的整数；完整坐标数至少为 `8×256` 时，标量与
密集行可用这 256 项完整计数复现原 median／MAD。两个中位 rank 均保留，偏差用二倍整数坐标
归并后恢复原浮点尺度。原生 16 位或浮点输入继续使用原统计 owner。完整输入、
峰与来源摘要逐值保持，不按 corridor 或所选峰缩小统计域。新增计数缓冲、结果与单行转换的保守界为
`(9r+8)Q+16384+128r` bytes；在该坐标下限及 `r≥1` 时不超过原四份 `float64` median／MAD 工作区
`32rQ`，原像素与资源预留保持。该等价归约归 `robust_statistics.py`，测量 owner 只以原图 dtype 和
完整坐标数选择算法，不按 format、候选或证明结果选择。
同一坐标下限适用于登记 uint8 的 tone 与 texture 绝对差。每条完整 float64 行使用 256 个单调区间
定位中间两个 rank，区间宽度为 1/16 灰度码，超出范围的值仍计入两端。两个 rank 属于同一区间时，
在该区间的原 float64 值中精确分区并取原均值，跨区间时复制完整一行再分区。中心值计数直接读取
原数组，分区只修改私有副本。原 uint8 相邻像素梯度的绝对值直接写入字节行，归一化直接从字节减去
原 float64 中心值，保留原有符号梯度。若原偏差严格过半在安全的
最小尺度阈值内，两个 MAD rank 均不可能让原有效尺度超过下限，直接采用该下限。其余行继续计算原 MAD。
连续字节行的原梯度和差值区间统一按完整行计数。总数不超过 2²⁴ 时，OpenCV 的 float32 计数及累计和
均为精确整数，原梯度的二倍码距可在 float64 中按原计数精确累加。更长的行保留整数计数和整数归并，
非连续行也沿用整数计数。原行零值严格过半时两个中间值均为零。区间编码不参与后续浮点运算。
原差值全在 [0,255] 且长度不超过 2²⁴ 时，先用双精度乘 16 并向下取整，再把 0 至 4080 的
精确整数饱和写入字节行。其余沿用先截限再乘的路径。区间内按原顺序取索引和原值，先释放比较掩码。
原信号、顺序、坐标全集和数值保持。额外峰值上界为 `8rQ + 17Q + 8192 + 128r` bytes，仍可由
同一四份工作区预留覆盖。
注册峰的连续原始整数坐标可将一次完整半高区间求交到原峰间分界，保留原位置上下界、符号和峰宽。
其它坐标沿用逐分区核验。密集桥接复用同一行已算出的响应掩码，并按原字段布局一次解码该行峰记录。
同一归一化块按走廊只定位一次列范围，逐行引用梯度、色调、纹理和有符号梯度四组原响应。
原始行身份仍从全行建立。每个峰仍核对原保留位、完整峰宽及其关联，掩码和峰表逐字符核验
小写十六进制、原长度和补位，原访问与内存预留继续适用。
已冻结的峰组直接逐项核验原坐标元组的整数类型和严格递增顺序，不再复制梯度段或构造相邻切片。
原生纹理批处理沿登记方向共用同一半开区间，同时核对测线两侧完整半径。仅在需要矩形时构造
对应的原始读框。按原核、区间和输入序号排序后复用同一分组键，同位置各峰仍独立回填。
同批内仅当区间长度、分块上限、最大查询高度、测线宽度、间隔与相干测量开关全部相同时，
可复用数值域检查及工作量和临时内存上界。复用表至多保留分组数的一半，使用排序结束后
释放的空间。规划分块时仅保留最近一组宽度和间隔的上限。各区间仍独立读取原图、累计
全部访问量并核对尾块和拼接，不跨区间复用像素响应。
片基与扫描背景之间的过渡直接取第一处非背景和第一处片基。两者之差须不大于短核且
严格小于长核，保证每个待测中心的长核左侧含背景、右侧含片基。整行最大通道和的两倍
可由 float64 精确表示时，各尺度仅在首末中心所需的完整原色范围计算有向响应。其余
仍从行首累计。判据、两尺度及全行预付量不变。原色回放仍须逐字节核对小写十六进制。
直接分隔测量逐条带取所有列读区的最小起点和最大终点，在此范围内保留原矩阵宽度、完整片基
色域与逐列掩码。范围外各列均无采样权限，保持为假。仍按整块上界预留工作量和临时内存。
可信峰组外的完整有限信号若在最不利的组内零值数量下仍有严格过半的零值，可直接给出精确零噪声中位数。
相邻原信号的符号变化直接提供分组位置，短序列的中位偏差沿用原两级中位 rank 和 float64 数值。
载片边界只对已准入的响应中心计算完整双侧核。原图为 uint16、前缀累计符合整数与半整数精确范围时，
从最早窗口到最晚窗口一次计算所需的中位数，其余原双侧核继续沿用完整响应。全原图读区、色域、
连通及报告字段以原形状核验。登记测量在首次构造完整结果时计入先已保留的测量内存，免除同一份
原峰和关联复核，成功与失败的工作账本均保留。
窗口均值在完整整数坐标连续、源域与原索引 dtype 均不越界时，用相同累计和的精确 slice 代替逐项
gather，保留原减法和除法顺序；乱序、重复、裁边及可能整数回绕的索引继续使用原 gather。密集结果
按行连续存放，减少后续统计跨步读取；坐标连续性检查在原索引数组构造前结束，临时量少于原四份
索引，原资源界保持。已由本函数 lower／upper 确认完整可观察的 gradient 和 texture 直接使用原连续
坐标，移除不可能生效的 clip 与重复索引副本；原始信号、核和完整域不变。
登记 `uint8` 密集原行以原灰度码与相邻两码的无符号绝对差计算窗口和。连续范围的完整前缀长度
若满足 `255L ≤ 2³²−1`，可从首窗起点到末窗终点在 `uint32` 中精确累加。
窗口的除法、有符号梯度及其后统计使用原 `float64` 值和公式。二维登记行内，右窗与向后移动
`window + 2 × gap` 个坐标的左窗访问同一组样本。若位移小于坐标数，两侧共享完整并集的只读均值，
每行连续且总长度小于两倍坐标数。上述整数域内，共享窗口并集非空、输入元素数在有符号
32 位范围且 `255 × window ≤ 65535` 时，由 OpenCV 水平滑动求和，锚点为首列，存为
`uint16`，只保留完整窗口。边界填充值不参与结果。需要时的连续行副本和窗口和合计每处
三字节，其余共享整窗沿用原前缀差。显式量化的原生强度和其它索引
沿用原浮点前缀，保守工作及缓冲预留继续按原完整浮点行计算。运行内身份在查询已登记整数序号时
沿用原 key 的哈希和相等判断，重复 key 与不可哈希输入继续由原身份 owner 处理。

内容占据使用原四连通格。当前最小内部距离为 1 格，每个已占据格天然满足该整数距离条件，直接沿用原
label。子格中可精确求和的 uint8 行先共享整数累加缓冲，再按原顺序执行 float64 均值和横向前缀。
当行内像素连续、行步长合法且整列最坏灰度和可由 int32 精确表示时，由 OpenCV 直接按列归约到同一
缓冲。列内像素连续且列步长、索引及灰度和同样满足 int32 范围时，借用转置视图对每个原列求和。
允许片道之间有行尾或列尾间隔。反向、不连续及更大范围保留原求和路径，子格和内容判据保持。

登记灰度的百分位采样继续沿 canonical TIFF 顺序。逐像素 luma 和灰度归一化沿原数组步长较短的轴
分块，写入同一 canonical 坐标的连续灰度输出。每块最多 128 行和 384 Ki 个像素，单行超出像素上限时
按整行处理。两份 float32 与一份 float64 缓冲共享同一块尺寸，原精度、计算次序和取整逐像素保持。
双精度归一化结果在截到 0 至 255 后直接写入 uint8 目标，省去整块中间结果回写。

性能合同是 24-source 完整用户路径平均不超过 5 秒；同一均值不超过 3 秒是明确记录但不阻断
提交、发布或平台 receipt 的 challenge。正式性能验证属于发布验收，绑定同一 release commit；
开发提交默认不运行该验证，也不要求每次提交生成性能 receipt。
平台入口与独立性能入口均先保存完整测量记录再验证 Gate；失败数据保留供诊断，但不能生成通过的
平台回执，也不在重试时静默覆盖已有失败记录。
`tools/verify diagnostic --performance-profile --sample-id <id> --output-root <new-path>`
可对固定性能 cohort 中显式指定的样片运行同一完整生产 CLI，并保存逐函数 `production.pstats`、
经现行 schema 严格校验的原始报告、源码／环境／cohort 与 source SHA。输出目录必须不存在；
不保留大 TIFF。该插桩诊断明确不参与速度 Gate，不生成正式性能 receipt，其耗时不能替代未插桩计时。
正式计时子进程同时由外部观察未插桩 peak RSS；该值与
带 cProfile 的阶段归因 RSS 分开记录。`runtime_peak_temporary_bytes` 只描述 detector 自报的有界
临时测量缓冲，不代表进程 RSS。Cross 与 sequence 两组 baseline 顺序测量，一组全部窗口消费完后释放
其像素数组，再测量下一组。Receipt 计入整组所有 trace 同时保留的底层数组和处理缓冲，slice view 不
重复计入底层存储；baseline 像素测量与窗口消费分别计数，不以单 trace 峰值代替整组峰值。
粗测短轴同样累计九条 trace 的全部保留数组，并叠加逐条处理缓冲；与 baseline 共用底层数组计量
owner。Sharp/broad 的别名和切片只计一次；原总资源上限不变，该 receipt 不证明 Python heap 或 RSS。
Profiler 将完整路径拆成：

```text
unattributed runtime → TIFF decode → workspace gray → coarse support
→ registered measurement → template alignment/decision → output deskew
→ sampling → TIFF encode/write → readback → publish
```

Detector 消费 8-bit gray、稀疏 aggregate profile 与有界局部窗口；仅 coarse short broad 在同一固定
trace 上消费原生 16-bit luma（第 6.3 节）。正式输出仍从已验证的原始 16-bit RGB 通过每-frame 反向 affine ROI 采样，不先旋转整张大图。普通 product path 在 deskew 和
workspace-owned report facts 冻结后、TIFF sampling 前释放 registered gray；development CLI 同样先
冻结完整 facts 再释放，只有 Debug Analysis 为画图保留。是否继续拆分 decode、优化 detector、
sampling 或 I/O 只由阶段证据决定。

人工检查目录中的 TIFF 副本在 macOS 文件系统支持时使用系统写时复制，独立保留完整原 TIFF 和文件元数据。
跨卷或系统未提供克隆时由普通文件复制完成同一输出。 [Darwin 文件克隆接口](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/man/man2/clonefile.2)

Affine sampler 独占每格 contiguous 输出缓冲，writer 完成一格后才分配下一格，避免相邻大 crop 同时
存活；vertical 工作区统计与 deskew 使用灰度转置 view，registered interval 使用连续 slice view。Transition-line
cache 只在单个 source 内复用并在 source 结束时清空。这些优化不得改变 observation、placement、
winner/runner、provenance、footprint 或输出像素。
Huber 拟合后一次登记每条原测线的残差最小点。并列时继续使用原信号强度、源 ID 和输入顺序，
拟合器、原点选择、重新拟合条件及逐点误差保持一致。
原最小二乘点远离斜率边界，全部残差处于 Huber 二次区且其有界梯度已满足原终止精度时，直接保存
同一首点评价值。原损失、边界梯度缩放及停止条件保持。相邻片基测线复用有符号扫描接点的批量检测，
每条测线仍仅接受自己的原读区，整段外侧的原 RGB 复算保持。
片基、接触面和扫描外缘的原生条纹或矩形区域共用 `twice_native_rgb_medians`。每通道最多 128 个
uint16 样本时在连续副本内排序，更多时只选中央顺序值。奇数样本保留中央原值的两倍，偶数样本
保存两项中央值的 uint32 精确和，维持小端编码。外缘各通道分别与本单元带符号的上下界比较，
逐像素合并所有越界结果，保留闭区间和原测量费用。
片基完整色面检验复用每个像素的最大有符号值。设所有色面舍入界的最大值为 E，只有整块的每个
最大值都严格小于 −E 或严格大于 E 时才省去逐面舍入检查。前者的所有色面均在界内且远离零，
后者至少有一个色面超出本面上界。等号或无法比较时仍核对整块各色面自己的误差界。
接近边界的像素仍先按原整块费用预付再复算，保留复查列、原有掩码、访问量与内存上界。
源 RGB 的空间 stride 能证明通道平坦 view 无需复制时，在每个 affine 分块已生成坐标的首末行上
以单调二分查找共同的连续列区间。区间内每一行均满足 authority 的 `[0,width-1) × [0,height-1)`，
三个通道共享双线性权重与索引；严格上界保证四个 tap 均在已授权源域内。转置、负 stride 与只读映射
等合法连续空间布局只借用原数据。左右剩余列、其它布局和大坐标沿用原块的 SciPy 模式，全部原块角点
位于像素中心闭域时使用 `constant`，其余使用 `grid-constant`，保留部分越界 tap。各列分区复用同一
分块缓冲，从原坐标取值并使用精确不等式，无需另建坐标、浮点 RGB、旋转图或 mask。
共享 kernel 保留 SciPy `order=1` 的逐次浮点顺序：第二权重由 `1-(1-frac)` 生成，每个 tap 先乘
行权重再乘列权重，按 `00,01,10,11` 顺序累加，再截断为 uint16。仅在已证非负的内区直接
截断坐标取得向下取整的索引，最后一次 float64 加法直接写入 uint16 目标。不能预乘权重或改为四舍五入。
两张整数平面先保存行列索引，再按行列步长将四个 tap 的最小存储地址合并到一张索引平面。
各通道按四个非负偏移借用源视图，共用该索引，首项直接写入累加缓冲。同一 ROI 在分块缓冲有余量时保留横坐标的
两项 float64 乘积，按原逐次运算顺序生成各块坐标。
坐标和数值始终使用 float64，黑色 `cval=0` 与恒等直接 slice 保持。共享 kernel 每块最多 64 行，
另按 ROI 宽度和每像素用量将工作块控制在 6 MiB 以内，单行超过时取一行，仍须满足下述原缓冲上限。
已授权内区用连续索引缓冲逐点检查后一像素的左采样地址是否等于本像素右采样地址，换行处也核查。
最后一点强制另读；若需补读的点不超过该块内区的四分之一，先完成左侧乘积，再在私有通道副本中
补读所有跳点并计算右侧乘积。64 位索引下私有副本只转换一次双精度。内区 N≥4，索引、跳点和补读
地址共至多 20N bytes，转换时两份通道值至多 10(N+1) bytes，总和不超过原 34N bytes。
其余块沿用逐点读数。两行、三通道的权重和加法次序保持。
内区至少 8 行、2 列且索引为 64 位时，还可复用上下行读数。设内区宽 W、点数 N，按行展开
左上地址 A，原图有符号行列步长为 R、C。先按原方法从左上修补出右上值。左下第 i 项借用
已修补的右上第 i+W−1 项，逐项检查两处左上地址差是否等于 R−C。末行额外读取自己已授权的
下方像素。左下修补完成后，右下沿用左右跳点表。两个方向的跳点数都不超过 N/16 才复用，
否则仍沿原路径逐行读取。跳点、补读地址共至多五组，连同两张索引面最多占 18.5N bytes。
转换时两份单通道值至多占 10(N+W+1) bytes，总和仍小于 34N bytes。地址比较使用退役的
第二张索引面，密集跳点检测在读取通道前完成。全程只改动私有副本。
仍按每像素 `7×8+4×sizeof(intp)+2` bytes 保守分块。两个索引面保存地址和差分，剩余两面覆盖
布尔比较及最坏全块的跳点索引，或稀疏跳点及补读地址、一个末点和至多四分之一块的 uint16 补读。
边界模式与原分块一致。边缘计算结束后，内区权重、地址和乘积在各自原缓冲的连续前段读写，
仍按原坐标访问源和输出。
横坐标缓存占每列 16 bytes，按原剩余缓冲预留。合计占用受原
`24×min(256,ROI高度)×ROI宽度` scratch 上限约束。连一行也无法容纳时使用原 256 行策略。
行起点超过 `2**53` 时沿用原分块以保留 `arange` 的量化结果。
单次 lattice fit 内，同一 slot 的不可变 adjacency prefix 系数只计算一次，供 START/END、矩阵、
固定 delta 与低秩 offset 复用；空 prefix 直接返回原空求和结果。缓存随该次 fit 释放，不跨候选或 source。
`TemplateSpec.roles` 只在该不可变模板实例首次访问时构造；角色顺序与 count 绑定，不缓存拟合结果。
每次 phase pass 的材料筛选、separator component resolution 与角色准备只执行一次，后续消费者显式
复用同一 typed resolution；不同 pass、直接观察子集与 source 分别准备，不共享权限结果。
Pitch 校准保留同一不可变模板，且无需检验新的 phase 假设或区间时，base fit 直接消费同一原输入的预拟合
结果。完整候选与测量账本随该结果传递，实际拟合只计一次。输入变化的拟合和最终邻接核验各自执行。
同一 phase 输入的坐标、角色与 separator 身份以 O(N+R+P) 只读索引供 seed 和迭代复用；索引绑定
原观察与 pair tuple，随该次 pass 释放。依赖 seed、拟合参数或邻接关系的匹配状态仍逐次计算。
同一 phase pass 另保留至多 16 份 `_linear_fit` 的完整数值输入及位置／W／pitch／拟合 basis，绑定该次原事实索引。
键保留有序 role／原始 fact 身份、完整邻接关系、direction、各轴及 gap／phase authority。
只有已完成的满秩直接最小二乘或有界直接最小二乘可在同一 pass 跨初始 W／pitch 复用数值解。
低秩拟合仍依赖原初值，不能省略。不同原始 fact 不因 ID 相同而复用；不缓存匹配结果、完整 fit、候选、
成员或权限，不跨 pass／source。命中后各 seed 继续独立执行身份保留、单调裁剪、关系实现和权限核验。
最多四轮匹配与原单调裁剪保持；H 个原 seed、R 个 role 的 lookup 保守上界为 `H(R+5)`。
Lookup 等于实际 evaluation 加 reuse；峰值项数不超过 16 或实际 evaluation 数。按最近使用顺序淘汰，
淘汰后继续原求解；失败／异常结果不进入缓存，正常和异常退出均清空。
执行前按最大容量核对原固定 32 MiB allowance；实际保留 E 项时，含一份当前 key 的逻辑字节上界为
`1024+(E+1)(1024+1024R)`，包括所持有的已实现邻接 relation 及其区间，与当时原 seed、候选同时
保留量合计进入 source 临时内存 receipt。
报告分别记录上述 lookup／evaluation／reuse／peak，不把数值复用计作减少离散 seed 或 Cross raw union。
单次 matching 的 expected role positions 和 Pareto compatibility axes 各计算一次。候选范围为空、
分隔缺一面、两侧已绑定或缺少固定宽度配对的对边时，跳过相应的空搜索。单边候选仍按原顺序
核验，起边用掉的原观测不得再次绑定为结束边。固定 W 的区间
相容性直接比较差值端点。联合可行投影共用一条顶点路径，保留完整联合约束与求解上限。
原生双边界与 fixed W/H 的二维集合共用区间矩形和有符号跨度条带的交点枚举，每次计入 12 个端点
组合检查；点、线段和空集沿用同一闭集判据。孔径不再为该集合调用通用 LP，完整联合格点约束仍由
原投影求解。单次联合投影只求解一次完全相同的支撑方向，结果随该次投影释放，不跨 placement 或
source；计数只包含实际 LP 调用，原 64 个方向与 32 个顶点上限不变。
两条坐标轴按各自目标符号求出的完整二维极值点完全相同时，该点也达到两个目标的任意正线性
组合。绝对值相等的两系数可直接查询同象限已求出的对角方向。其余斜向由对角方向和绝对值
较大的轴正组合，只有二者给出同一个完整二维点时才可复用。均限本次同一对表达式，不以容差
判等，不拼接两次求解的分量。其余方向按原约束求解。每个查询方向仍计入原上限并参加凸包检查。

同一片带的一次完整竞争重建中，实测栅格、余片或额外首格分区可保留至多六份已合格成员的原始足迹引用。
另预留 64 KiB、至多 65,536 个比较单位。除新成员的 placement 编号外，全部输入字段和原始分区
区间须逐项相同，浮点保留零的符号。命中时按新成员重建投影、足迹和上级编号，复核本格保护、
可见范围、余量与整组资格。仅实际求解记极值次数，复用次数和比较另记。普通报告按顺序核对
先前已付款的父项及比较费用，独立重建原始足迹。缓存未命中或余量不足走原计算，不跨源保留。
同一 placement 的多格联合投影中，两个相反的单位系数消去共享位置和过片距离。仅限同一约束系统、
完全相同的 float64 目标向量字节，复用已成功求得的宽度极值解。每格仍以自己的两个表达式重新投影，
校验其全部方向和顶点。只在变量数不超过 16 时保留至多两份向量及解，数值载荷至多 512 字节，
纳入原投影的 2048 字节固定临时量。直接边和单格投影不借用其它格的解。报告 schema 为 315。
一次足迹计算默认在每个角色保留上一条边界线。仅当本成员已预留 512 KiB 支撑偏差缓存时，原始足迹、
偏差闭合、保护足迹三个先后阶段可复用这份空间。每次足迹至多保存 256 条线，每条预留 1 KiB，
按角色、实际位置和斜率完全匹配。保护足迹另可保存至多 128 个外包支撑凸包，每个预留 2 KiB。
按本格扩张后的起止坐标、共同斜率及上下边各自起止位置的七个 float64 原始字节值核对，分别保留
有符号零。全部相同才复用四角计算，缓存满后逐项计算未命中值。每格每次独立释放，原状态与保护记录
仍严格逐项配对。轴对齐矩形按原凸包顶点顺序与面积判据就地排列，任意斜边和退化形状继续使用原凸包。
最终联合凸包覆盖所有状态，逐成员预算与工作量上界保持。
在同一格的联合状态中，初始保护可分别复用行进轴与横轴的计算。行进轴要求与前一状态的起止坐标
分别为同一对象，横轴要求与首组对应位置的上下坐标及斜率分别为同一对象。首组长度只用于定位，
缺项或乱序时仍逐项比对。只读取当前格已有的初值，后续测线准入、两轴闭合、逐角扩张及预算使用
各状态自己的可变记录，不跨格保留数据，工作量上界与计费保持。
四个不同顶点的凸包沿用相同的排序、转向判据和面积运算顺序，直接执行单调链的四点分支。
原测线连续性复用同一坐标 tuple 精确求出的首末坐标和中位间距，最多保留 64 个数值键。连续段、
缺测允许范围和分区资格仍从当前支持点逐次核验。
原轨迹点数少于最少独立测线数时，在排序前停止，仍按完整轨迹预扣原费用。线拟合中长度至多
64 的有限 float64 向量可用原值排序求中位数，偶数仍先加后除，保留有符号零和溢出行为。
原峰组外噪声可直接读取已经确定的一个或两个中间秩。非有限数据、求和溢出及其他类型沿用
原 NumPy 归约。位置和方向共享同一次拟合的残差绝对中位差，角度和边界报告复用同一组内点的
绝对残差中位数。每次只用局部临时量，不缓存跨组统计。
删除至多 32 个有限 float64 样本时，可按升序逐个跳过被删秩。至多 16 个可靠梯度按原索引直接
比较正负分段，保留不相邻位置、相等值及零值的原始语义。
原峰按索引断点逐组读取。宽缓材料峰另在极性或背景侧改变时分段；段内连续索引直接定位首个最大值，
随后单独复核组外可测的半高尾部。窄峰的可靠梯度仍按原索引逐项取值，单个峰不构造分峰中点。
同一输出复用已生成的 feasible footprint；每个联合状态的四条边各物化一次。单帧保护闭合仅按本帧
role/support 缓存孔径位置极值，最多 `2 × (1 + 联合状态数)` 项，每项至多两个浮点值，返回后释放；
原生 trace 准入、状态乘积、保护范围和预算判据保持一致。报告转换只缓存最多 256 类的转换类别、
frozen 标记与公开字段名，避免每个节点重复识别同一类型；不缓存 source 值，原 bytes／Enum／dataclass／
mapping／sequence 优先级和不透明对象行为保持。
公共 `typed_read_model` 单次转换最多保留 4096 个 frozen model 的转换模板，命中后复制独立 dict/list 树，不共享可变分支，
按最近使用顺序淘汰旧模板，调用返回即释放；全标量 dict 复制保持独立，Enum 的 opaque 容器行为保持。
模板命中后先浅复制 dict，再只递归复制实际 dict/list 子节点，避免先重复扫描标量再重建同一容器；
不透明叶子仍保留原对象。JSONL 使用紧凑 UTF-8 编码，同一完整规范树不再建立第二份循环引用映射；
非法递归输入仍在完整编码阶段失败，不向既有文件追加不完整记录。字段、数值、Unicode 与重复事实保持。
`photo_geometry_summary` 与生产 record 的私有写出视图共用同一份完整几何事实组装。公共摘要继续返回
独立可变树；生产只读写出在同次转换的 frozen 模板命中时直接引用已有转换结果，省去重复树复制。
该私有视图按所有权只读，不是新的不可变容器：CSV、JSON、控制台及进程传输只能读取，不得原地修改；
不作为可编辑 read-model API 提供。普通 dict/list 输入仍先转换为快照，既有 opaque 叶子例外保持。
私有视图中的直接峰、跨高与宽材料峰、原生背景纹理及其查询、峰组及峰引用按准确类型直接读取
已声明的字段，内部缓存属性不进报告。这七类明细随整份测量复用，无需逐条占用通用缓存。
同一写出视图另按对象身份保留最多 1024 份逐成员和共同输出范围、原照片边界观察及至少含两个
准确类型 `FiniteInterval` 的纯区间元组，短轴拟合也计入同一上限。保留原对象并核对身份，满额后继续原转换。共同输出与
逐成员保护范围、原 Cross 观察在既有 JSON 分段上限内可复用同一视图的编码，逐处仍写完整正文。
同一成员的相位和邻接核验若引用同一份测线覆盖元组，至少两条且均为准确类型
`AdjacencyTraceCoverage` 时，私有视图以原有 4096 项 LRU 复用这份转换结果。只对同一对象的
`trace_coverage` 列表复用编码，所属的区间、是否需要推算和各自的资格仍按原位置分别写出。
其余转换共用 4096 LRU 与类型元数据缓存，不跨 source／调用保留值；不同字段的相同冻结
事实只复用当次模板。Worker 仍在 `REPORT_BUILD` 完成树转换，不把原始事实图延迟交给 writer。
JSON 字段、值、非有限数的既有编码行为、完整诊断、CSV 读取与失败时不追加半行的事务合同保持。
私有写出视图另在每次转换按原查询登记上限保留最多 64 份完整原测量的转换结果。JSONL 写出按固定
字段路径核对原登记测量、接触片材阶段、完整照片作用域、登记和 sequence fit 的对象身份。
完整竞争证明与原成员记录中的同一作用域、源域、拟合、联合格点权限也可按对象身份复用编码。
最终输出范围与几何事实一起转换，仍以正式决定给出的输出顺序为准。最终范围、包围支撑各组的成员范围、
共同范围和短轴拟合可在同一记录内复用编码。独立复核的上下边绑定及短轴拟合共用相同上限，
先处理已有路径。相同数值的不同对象各自编码，保留有符号零和全部重复字段。额外路径最多
访问 8192 个列表项。编码片段可以跨同记录内的嵌套层复用，单条记录至多保留 1024 个对象和 64 MiB
逻辑字节，包含片段引用的计量。各字段仍写完整 UTF-8 正文，满额后由原编码过程继续，所有内容编码
成功后追加整条记录。
原图分隔、片头片尾、短轴边缘、连续桥接峰及掩码、光学测线、片材测量、整端纹理与局部边线
原色块中的大段栅格文字
只在指定字段检查。每条记录另查至多
8192 个列表项，标记至多 1024 处长度至少 16384 的纯 ASCII 字符串。逐段排除双引号和反斜线，
用原字节的无复制视图确认最小码值至少为 32 后，原字节加 JSON 双引号直接写入编码片段。
其余内容及超出范围的字段保持原编码，
共享证明仍按完整字节和片段引用计量，保留全部转义、字段顺序和写入前校验。
报告投影与 JSON 分段编码在正常及异常退出时解除递归函数间的引用，避免原始事实、转换结果和
已编码字节继续被临时缓存持有。四个字段均为普通整数的精确 `Box` 直接产生新字典，保留类型标记
检测，子类和非整数坐标沿用逐字段转换。
单 Python 线程的 CPython 命令行工作进程在处理单份源文件期间将低于 16384 的正数第零代回收阈值
临时调至 65536，减少反复遍历仍存活的测量和报告对象。循环回收始终沿用原开关，其余代阈值保持，
正常和异常退出都恢复原设置。已有多个 Python 线程、回收关闭或阈值为零时保持原配置。
`FiniteInterval`／`PositiveInterval` 的固定 minimum／maximum 值直接构建独立叶子 dict，不占模型模板
名额；非标量端点仍走原转换，子类继续按其全部公开字段转换。
精确 `ObservationId` 类型沿用原 opaque 字符串语义，直接保留原对象，减少每个标识重复进行通用类型判断；
其子类继续使用原转换优先级，dataclass 子类的公开字段仍须完整输出。
该复用不缓存物理评估、成员资格或跨 source 结果。
同一历史成员的 Cross 上下文建立后，其 membership 投影覆盖和局部精修闭合只核验一次，资格检查与
最终成员账本引用同一不可变摘要；上下文变化及其它成员仍独立重建，不重复扫描相同 raw 并集。
粗边共同方向闭合复用 `physical_line_region_in_slopes`，以共同斜率区间直接初始化联合位置/斜率域，
再裁剪完整原始物理区间；零宽斜率、点和线段均保留，不对斜率额外应用像素容差。单侧准备和每对
共同方向、代表拟合与连续性绑定完整原生输入。完整成员验证内用一个显式传递的准备对象复用不依赖 H 的
原始配对几何，key 包含完整 query、两侧事实、原 track 与 reference，最多 256 项，满额后继续原求解；
同一准备对象另按完整侧事实复用最多 512 份原始 track，成员的 remaining bound 仍在访问准备前核验，
side receipt 保留逐成员登记访问与可用事实数量，实际数值准备由独立工作字段计数。
不建立新候选或删减配对。每成员仍独立核验自身 H/span、纵向域、覆盖与权限，不缓存配对资格或 Cross
结论。逐成员记录准备 lookup 和实际 preparation 次数并计入工作；预留最坏保留字节，最终峰值包含实际
准备量。准备对象随本次全集验证结束释放，不跨 source 或规范 selection/Gate 复用。
同一 direct-role 账本复用已经核对的 trace lattice 与 region counts，避免再次扫描相同原生观察；角色、
separator、source-W 与最终权限仍按本成员独立判定。
同一账本还保留按当前模板间隙上限解析的原始分隔连通分量，按每条登记带另计 2048 字节。
连续性检查直接复用这一结果，原测量、重叠边对和未筛选的分隔带仍逐项核查。首次竞争投影只为
恰有一边已绑定的邻接生成临时反证读区。最终检查仍覆盖每一道邻接。
完整成员核验有连通分区时，令 P 为该分区复查的工作上界，原临时量 `8192+64P` 字节和
局部边界分区索引临时量取较大者，另计同时存活的查找与拟合存储。预检及最终报告使用相同上界。
同一次最终 lattice 闭合内，fit 对象及评估输入均未改变时保留刚建立的权限事实；状态变化本身不重建
相同事实，重新推导或绑定的 fit 仍完整重建。成员工作以 `phase_authority_check_bound` 表示四阶段权限检查的
保守上界；已登记关系传播成功后增加一次自身权限重建，与实际原始几何 preparation 次数分别记录。
全集验证的 direct-role 输入准备绑定完整 observations、separator、measurement sets 与 outer boundaries，
仅保存最多六份按完整 template 区分的只读原生索引，以及一份 intrinsic 输入索引；角色绑定和本成员
source-W 的资格仍逐次独立核验。不同输入拒绝复用，满额后继续原准备；lookup、实际 preparation 与
保留字节独立记账，最坏内存在执行前预留，准备对象随本次全集验证结束释放。
原生补边、晚期投影和关系传播也在该准备对象内复用最多六份按完整 template 区分的全部原生 fact、
完整 separator support 与 projection pair 输入，不包含成员映射、source W 或求解结果。补边保留弱线、
原子 component 资格和唯一性核验，不把 projection pair 当作其原子资格。每份保留上界为
`4096 + 4096H + 4096S` 字节，执行前
预留六份保留量及一份当前准备量；满额继续原编译，权限与连续拟合仍逐成员执行。
Coverage 的闭整数区间先按原浮点邻接判据合并，再建立最终 typed 区间；取整、query identity 和完整
坐标计数保持，避免为每个临时交集重复构造区间。
原生峰关联按登记测线和源坐标排序。重复测线组共享原两条测线的允许距离，在对侧有序原峰内移动上下界。
连接仍逐项使用原浮点减法与闭区间，按原 raw pair 顺序合并，继续计入全部已登记原点对和相同临时量上限。
最大覆盖区间按原端点与中点登记闭区间进出事件，保留相同最大覆盖及全部并列原区间，沿用原工作上限。
每个成员另建一份 `AdjacencyCoveragePreparation`，绑定完整 measurement tuple 和 template，只保存
已执行 query 的 transition ownership 与精确 required interval 的中性 trace 覆盖。incomplete query
的 trace 仍计入 required；每次从当前 fit 的 full intervals 重建 corridor，并按本次 observed ordinals
重新生成 `normal_inference_required`，不得复用完整资格包装。缓存最多 `C = 6(N−1)` 份 corridor，
满额继续原计算、不再保留；该对象随单成员验证结束释放，不跨成员复用。Q 为 query 数、T 为全部 query
的 trace 并集大小，预留 `4096 + 128ΣTq + (C+1)[256 + T(512 + 128Q)]` 字节，含一份当前计算量，
在成员执行前并入原临时内存上限。同次登记逐条核对有序的归属区间和查询身份。与首条测线
完全相同的测线，在同一走廊内只求一次整数并集，各测线仍有独立的坐标、记录与完整性校验。
不完整查询的测线仍须计入总数。input preparation、corridor lookup 和实际计算分别计入工作；
原逐成员覆盖与权限的逻辑检查上界保持。

正式输入限于单页 unsigned 16-bit、RGB 三通道、contiguous TIFF；压缩接受 `NONE`、`LZW`、
`DEFLATE` / `ADOBE_DEFLATE` 或 `ZSTD`。Orientation 1–8 在 decode boundary 规范化，输出写
`Orientation=1`。

`tifffile + imagecodecs` 独占正式 TIFF I/O；OpenCV 只作有界测量，SciPy 只作数值拟合与 sampling，
Pillow 只在 Debug Analysis 时延迟导入。生产默认 `--jobs 1`、上限 3，内部数值线程固定为 1。
Orientation 规范化返回共享解码缓冲的翻转／转置视图；读取器独占原存储，测量只借读，视图保持其
生命周期，不另存整张 RGB。非连续 RGB 的百分位采样按规范图像行优先的平坦索引取原步长样本。
普通数组三个通道在内存中相邻且正序时按一个六字节像素一次读取，其他布局与数组子类仍逐通道读取。
不构造逐样本坐标向量，样本量仍受原上限约束。逐格输出缓冲仍连续，像素与坐标映射不变。

输出先写同父目录 staging，全部完成后一次 rename 到尚不存在的 target。程序不覆盖、接管、遍历或
删除旧 target。
发布采用操作系统的原子不替换语义：macOS `renamex_np(RENAME_EXCL)`、Windows `os.rename`，
Linux开发/CI使用`renameat2(RENAME_NOREPLACE)`。目标在最终检查之后才出现也必须拒绝；平台或文件系统
不支持时安全失败，不回退到可覆盖的POSIX rename。发布前取消或发布失败只清理本次staging，允许随后重试。
原子发布已成功后收到取消则保留完整target，再次运行须另选新目录。

## 13. 源码 owner

下表中的 `photo_geometry/` 指 `x5crop/detection/photo_geometry/`。

| 路径 | 唯一职责 |
|---|---|
| `x5crop/formats/` | format 设计 W/H、统一混合 W/H compatibility、分格式 raw aspect calibration、enclosing-support aperture-center calibration、gap 搜索中心、holder count 与输出保护常量 |
| `x5crop/configuration/`、`x5crop/runtime/` | format/count/deskew mode 输入、matched-holder resolution 与 source workflow |
| `x5crop/detection/source_core.py`、`evidence/scan_canvas.py` | source/lane 与 matched-holder authority |
| `photo_geometry/coarse_strip_support.py`、`coarse_enclosing_model.py`、`coarse_enclosing_support.py`、`template_coarse_sides.py` | role-free coarse query、sharp/broad 固定 trace view、粗片带 interval、完整 raw side、Cross 内的单侧登记与共同物理闭合 |
| `photo_geometry/template_measurement_plan*.py` | pixel-free 模板、有限 query intents、停止与工作上界 |
| `photo_geometry/exterior_region_measurement.py` | 生产未请求计划及纯独立诊断 API；固定外侧带的全列区域／弱信号事实、身份与实际工作账本，不授予片夹或输出权限 |
| `photo_geometry/native_background_texture.py` | 原 transition 的原生二维纹理核、完整源域、整批工作预检及角色纹理依据；不授予边界身份或连续性 |
| `photo_geometry/native_texture_profile.py`、`native_texture_batch.py` | 原生两轴差分的同序数值核、原窗口并集内的有界复用及可重放工作；不改变原窗口或新增测量权限 |
| `photo_geometry/native_coherent_texture.py`、`coherent_boundary_roles.py`、`coherent_sequence_roles.py`、`coherent_exterior_flanks.py`、`coherent_cross_roles.py` | 原窗口内精确有效均值场的两轴纹理、完整 Sequence／Cross 角色投影、长轴过渡范围外的反证及来源费用 |
| `photo_geometry/photo_frame_polarity_tracking.py` | 已获权照片域内的同极性原点追踪、强度／连续性／完整物理域准入及全部追踪资源上界；不新增像素或照片身份 |
| `photo_geometry/template_photo_support.py` | 本解释完整独立原生照片范围、全部照片的原 lattice／纹理支撑及整批 metadata 上界；不读取像素、替换模板边或选择解释 |
| `photo_geometry/template_photo_frame_support.py`、`template_photo_frame_measurement.py` | 原生边及独立 W 确定的逐照片域、原 query 全峰视图与严格 measurement scope |
| `photo_geometry/template_lattice_photo_domain.py` | 原直接 lattice 或已独立闭合校准 Grid 的完整模型测量范围，以及真实坐标／完整格式 W／顺序的有序链范围；弱项只扩大保护，不授予角色或拓扑 |
| `photo_geometry/template_photo_frame_registration.py`、`template_photo_frame_cross.py`、`template_photo_frame_collection.py` | 逐照片原 tracker／fitter 重用、完整竞争及整批共享剩余预算；不改写全图竞争 |
| `photo_geometry/template_photo_frame_resources.py` | 冻结真实 parent 后的 membership 输入、来源账本及分组资源预留与明确拒绝；不搜索、拟合或授予输出资格 |
| `photo_geometry/template_photo_frame_height.py`、`template_photo_frame_output.py` | 整源独立原生 H、部分角色 containment、完整逐照片共同窗口和启动工作账本 |
| `photo_geometry/template_photo_frame_output_size.py` | 从完整逐照片父账本独立确定公共输出尺寸，保持原物理 source 与全部竞争；不授予角色或缩窄成员 H |
| `photo_geometry/transition_peak_source.py`、`transition_peak_capture.py`、`transition_peak_validation.py` | 原峰完整来源、受限捕获及 field／baseline／query view／raw 引用对账 |
| `photo_geometry/coarse_native_association.py`、`coarse_native_association_model.py` | 候选无关的 coarse／native 原峰对应、完整延续集合的共同必要约束及一次性联合物理域 |
| `photo_geometry/native_trace_bridge_measurement.py`、`native_trace_continuity.py` | 原查询密集尾段、完整原峰桥接及同一已获权 Cross 边的独立连续资格；不授予照片序号或终端权限 |
| `photo_geometry/native_support_connections.py`、`native_support_connection_model.py` | 原 scoped 支撑的最近网格邻域测量、完整峰竞争传播与共享输出坐标证明；不授予 AP、照片或终端身份 |
| `photo_geometry/native_photo_material_membership.py` | 已独立定位照片的原生边框材料、外缘连接、跨原峰二维纹理、成员反证和资源回放 |
| `photo_geometry/native_scoped_photo_texture.py`、`native_scoped_texture_stage.py` | 保守同照片内部的原生纹理反证、原边与原组关联以及共享的载片读取工作 |
| `photo_geometry/native_photo_exterior_front.py`、`native_photo_exterior_stage.py` | 同照片完整短轴测线、原内容与 TIFF 外缘连通证据，以及唯一原外框的完整反证账本 |
| `photo_geometry/native_scoped_carrier_extent.py` | 复用原上下外框证据并量测全宽外侧保护，保持原尺寸、成员和资格 |
| `photo_geometry/native_joined_carrier_extent.py` | 核验相邻照片原片材的同像素接续与目标全宽外侧保护 |
| `photo_geometry/native_carrier_color_extent.py` | 按同格实测片材及全部独立原色域核验目标全宽外部 |
| `photo_geometry/native_exterior_cross_support.py` | 核验从已独立确认照片外侧贯通待测区的原 RGB 过渡，为保留解释的推断 BOTTOM 提供完整外侧界限 |
| `photo_geometry/native_dark_carrier.py` | 同侧实测短边与暗背景上的连通片材、原峰接点、对侧连续响应及双侧保护范围 |
| `photo_geometry/native_composition_extent.py` | 逐格复核双侧片材，保留每份解释的原始测线和角点，检查可收紧的短轴外推 |
| `photo_geometry/native_raster_exterior.py`、`native_optical_margin.py`、`native_registered_margin.py`、`native_registered_end.py`、`native_anchored_margin.py`、`native_enclosing_margin.py` | 读取完整短轴或两道实测分隔之间的外缘、转角与片材接点，逐格重放扫描背景范围及所有成员保护 |
| `photo_geometry/measured_transport.py` | 逐格核对全体成员的长轴保护，依据两端与共同画幅收窄过宽留白 |
| `photo_geometry/aperture_height_margin.py` | 用不同格的原图测线复核共同高度，等量收窄本格保护外的短轴留白 |
| `photo_geometry/template_partition_delivery.py` | 依据连续片基、完整分区和全部存活成员复查扫描尽头内侧的空余 |
| `photo_geometry/inferred_contact.py` | 用原生双尺度分隔观测、邻格身份和完整宽度范围复核内部推算边 |
| `photo_geometry/native_terminal_balance.py` | 复核首末格内侧分隔的双面原测量与角点，收窄已确认的单侧留白 |
| `photo_geometry/native_separator_face_extension.py`、`native_stock_partition.py` | 原分隔双面、同一片基到真实外缘的连接、片带终端及照片分区 |
| `photo_geometry/native_terminal_stock_faces.py`、`native_contact_separator.py`、`native_contact_spectral_faces.py` | 真实末端片基的两面及原接触边的独立正宽分隔证据 |
| `photo_geometry/native_terminal_exterior_prefix.py`、`native_scanner_stock_partition.py`、`native_stock_raster_boundary.py` | 真实扫描背景、原生片基分隔及各格可见范围的独立测量 |
| `photo_geometry/native_single_aperture.py`、`native_terminal_fragment_contacts.py` | 同一画面连接实际分隔和扫描末端的独立长边，以及早期扫描域的完整照片反证 |
| `photo_geometry/native_partition_exterior.py` | 绑定已证实分隔与同源 TIFF 外缘，逐列核验完整外侧和固定框保护范围 |
| `photo_geometry/native_divider_ordinal.py`、`native_strip_registration.py`、`native_single_scene.py`、`native_divider_leader.py`、`native_divider_stock_face.py`、`native_divider_terminal_scene.py`、`template_partition_order.py` | 整条片带曲线、单格画面方向、原始分隔边对、片头接缝、贯通片基与实测接面、终端画面、扫描外缘接点与两点竞争的独立序号核验 |
| `photo_geometry/native_clipped_optical_ordinals.py` | 原 TIFF 边缘处不透光引片、同源扫描边轨、另一端外域和全格光学分区 |
| `photo_geometry/native_connected_divider_ordinals.py`、`native_raster_divider_contact.py`、`native_partition_scene_inventory.py`、`native_paired_partition_texture.py` | 原生片基供样、实测分隔、扫描轨与 TIFF 边缘接点、按物理分区复测真实场景与照片序号 |
| `photo_geometry/native_projected_ends.py`、`native_projected_height.py`、`native_projected_band.py` | 扫描端续读和双序列核查、独立画面高度下限、与原始片基连接的短轴保护范围 |
| `photo_geometry/native_projected_width.py` | 两道片基墙之间的独立测宽、与测高读区分离及端格画面归属核查 |
| `photo_geometry/native_projected_head.py` | 原片头宽片基、两套完整顺序和首格见证点分离 |
| `photo_geometry/native_projected_scene.py` | 沿原端格画面复测连续细节，保留原测线的完整过渡核及共同父项 |
| `photo_geometry/native_projected_scan.py` | 复核片尾全高扫描背景，闭合上下保护带并为相邻两格保留整道分隔 |
| `photo_geometry/template_projected_output.py` | 原始贯通片基各格的历史边界、原峰、两组投影和整幅保护核验 |
| `photo_geometry/native_projected_wall.py` | 按原父项逐点复核分隔旁的画面核，检验同一条原边必须满足的全部测线 |
| `photo_geometry/native_paired_strip.py` | 全黑长片头、双面暗带与多处原片基供样的完整对应，首末画面连续性与内部纹理复测 |
| `photo_geometry/native_neighboring_stock.py` | 近邻暗带的完整光学读区、两条独立画面序列及逐处分隔反证 |
| `photo_geometry/native_profile_stock.py` | 从原峰定位整条曲线的稳定暗带，逐道留出本带核对片基并双向验证照片顺序 |
| `photo_geometry/native_profile_segment.py` | 核对暗背景接点、局部连通片基、原始峰及两侧反差，保留未测段的倾角范围 |
| `photo_geometry/native_profile_surround.py` | 核对暗背景四边的完整原窗和逐像素离开位置，按两侧实际连通范围保护相邻画面 |
| `photo_geometry/native_profile_front.py` | 从独立的整格画面向分隔连续核验原色、纹理和测线，保留同一父项 |
| `photo_geometry/native_profile_width.py`、`native_profile_height.py` | 核对两张内格的独立宽度及与测宽读区分离的成对高度 |
| `photo_geometry/native_profile_scan.py` | 从四侧原始背景及相连的片带核实全幅范围，邻格共同保留完整分隔 |
| `photo_geometry/native_profile_tail.py` | 核实短片末张后的完整片基与实际接点，逐格区分远端纹理并保留原始见证 |
| `photo_geometry/native_tapered_stock.py` | 未贯穿分隔的双侧原峰、共享保护范围、原格归属与完整画面序列复核 |
| `photo_geometry/native_seam_coverage.py` | 同一实测可见高度内的分隔保护、接触格双侧复核和各成员邻接范围 |
| `photo_geometry/native_closing_stock.py`、`native_closing_scenes.py` | 复核多道片基供样、分隔实际终止范围与两条独立原图画面序列 |
| `photo_geometry/native_closing_field.py`、`template_closing_field.py` | 分隔消失时的整幅扫描界限、双侧保护、短轴原峰及逐成员固定窗口 |
| `photo_geometry/native_wall_scene.py` | 从已测画面向真实分隔连续补读，核对完整颜色和同线画面纹理 |
| `photo_geometry/native_tapered_faces.py` | 复核未贯穿分隔两面的片基、画面方向和原峰身份，反证历史中用反的直接边 |
| `photo_geometry/native_tapered_terminal.py`、`native_stock_photo_contact.py` | 审核两端扫描外缘、连续片基及原生宽峰与画面的接触，区分外缘反证和内侧坐标资格 |
| `photo_geometry/native_tapered_scan.py` | 核验四边连续暗段、原始分隔接点和完整可见范围，保留未贯穿区域的双侧保护 |
| `photo_geometry/native_wall_contacts.py` | 复核贯穿片基与两侧单向接触格，只解除已证实的重复外扩，保留开口间的完整共同保护 |
| `photo_geometry/native_neighboring_output.py` | 近邻暗带的整幅可见域、首末格保护与首格之前的内容归属 |
| `photo_geometry/native_strip_departure.py`、`native_strip_binding.py` | 原测线双尺度片基接面、弱响应保护、宽条带补读与分隔两侧原峰对应 |
| `photo_geometry/native_literal_stock.py` | 连续长片头、分隔与双侧扫描外缘的共同测量，实测分隔边对与保护扩展的区分 |
| `photo_geometry/native_signed_seam.py` | 用已确认的片基分隔和相邻实测边复核共同宽度推算侧的外推范围 |
| `photo_geometry/native_reserved_leader.py`、`native_reserved_role.py` | 保留额外指定格，核对不同画面、扫描出口及每份排列的完整边界范围 |
| `photo_geometry/native_bracketed_size.py`、`template_bracketed_output.py` | 额外首格下独立实测宽高、全部历史边界与整条可见范围保护 |
| `photo_geometry/native_divider_scene_pair.py`、`native_paired_roles.py` | 贯通分隔两面三区的原图纹理、候选边及其对侧的画面反证 |
| `photo_geometry/native_connected_partition_scenes.py` | 片尾扫描外缘衔接与连通分区内逐格两端、短轴两侧的原图纹理 |
| `photo_geometry/native_partition_anchor.py` | 完整分区内定位边的原始测线、跨高度观测、中线画面界和等距解释反证 |
| `photo_geometry/native_partition_width.py` | 沿全条原色测线复核四处独立片基接面，提供两个完整的照片宽度区间 |
| `photo_geometry/native_stripe_face.py`、`native_stripe_width.py` | 全条原色局部边归属、首格连续画面和独立宽度、片头最大跨度反证与共同窗口原始保护 |
| `photo_geometry/native_terminal_strip_texture.py` | 短端分区中的原图纹理、跨全片的独立画面核验和端格宽核材料原峰 |
| `photo_geometry/native_terminal_cross.py`、`native_regional_stripe.py` | 核验连续画面格到片基的过渡、跨三区实测分隔及原生局部边接回 |
| `photo_geometry/native_short_end.py`、`template_short_end_output.py` | 短端逐列实测、独立照片宽度及历史全集可见范围与固定窗口核验 |
| `photo_geometry/native_sustained_stock.py` | 多余暗带的连续行排程、原图两向画面序列及逐测线完整范围扩展 |
| `photo_geometry/native_interior_pair.py`、`native_interior_pair_conflict.py` | 供样分隔两侧四面实测、共同尺寸证据与原绑定全域反证 |
| `photo_geometry/native_interior_order.py`、`native_interior_size.py`、`native_interior_divider.py`、`native_interior_terminal.py` | 保留未观察内格时的双向照片顺序、独立宽高、首处分隔方向及扫描端点复核 |
| `photo_geometry/native_interior_field.py`、`template_interior_field.py` | 保留内格时的整幅实测、扫描外缘与画面接点核对、逐版边界保护 |
| `photo_geometry/native_transverse_contact.py` | 片基分量的双尺度连接、连续暗部画面和两张内格的四处有向接面 |
| `photo_geometry/native_opposite_stock_rim.py`、`native_interior_scan.py` | 两道外墙另一侧的接面、扫描前缀、整条及逐格可见范围 |
| `photo_geometry/native_scan_sections.py`、`template_scan_delivery.py` | 逐格扫描外缘范围、共享序号证据与全部成员的成片复核 |
| `photo_geometry/template_material_pair.py`、`template_bracketed_output.py` | 材料争议的原边保留、独立分区宽度与逐成员全片保护 |
| `photo_geometry/native_scan_end.py`、`native_scan_end_model.py`、`template_scan_sequence.py` | 引片、独立起边、实测扫描截断和完整排列的可见域资格 |
| `photo_geometry/native_divider_review.py` | 贯通分隔内的逐格场景范围、原整源提案与次选的实际覆盖比较 |
| `photo_geometry/native_paired_terminal.py`、`native_paired_roles.py` | 端格与扫描背景之间的片基连通、原生接面、扫描外沿误用和内格单侧锚点宽度反证 |
| `photo_geometry/native_raster_strip_texture.py`、`native_signed_stripe_plan.py`、`native_raster_scene_neighborhood.py` | 单侧完整外缘、两端背景、原生极性定位、直接或截断接面分区及各格画面原图复测 |
| `photo_geometry/native_raster_stock_flanks.py`、`native_signed_stock_crossing.py` | 从分隔到本格的片基与画面连续读数、单边定位下同一物理宽度与接面的反证 |
| `photo_geometry/native_raster_rim_height.py` | 截断分隔内格的原图上下边、成对高度及补测凭证 |
| `photo_geometry/native_terminal_rim_measurement.py` | 首末格的原片基连通、上下边配对与独立测高 |
| `photo_geometry/native_separated_partition.py` | 片带端部有余量时，按独立原图纹理与保守间隔核对各格画面身份 |
| `photo_geometry/native_separated_regions.py`、`native_uniform_scan_end.py` | 余片分区内的三区独立画面、首格投影和全部照片之外的恒色片端 |
| `photo_geometry/native_separated_contact.py`、`native_separated_run.py` | 余片端格的双面分隔、原图连续色带与相接纹理格复核 |
| `photo_geometry/native_separated_width.py`、`native_separated_rim.py` | 余片分区的实测照片宽高、内格双侧高度、独立边对和片基台阶 |
| `photo_geometry/native_separated_coverage.py` | 余片端贯通片基、逐列可见范围、斜切口与完整原模型保护 |
| `photo_geometry/native_raster_local_face.py` | 沿原拟合方向逐线核对从实测片基到未分配角色的照片边界的连续接面 |
| `photo_geometry/native_raster_stock_extension.py` | 复用已登记的分隔边对，在原图核验两侧片基、分区与相邻格的留白 |
| `photo_geometry/native_terminal_partition_size.py`、`native_terminal_partition_coverage.py` | 由首末格的实测接面、原内容格和独立分隔核验宽高，逐列核验分区外域与完整保护范围 |
| `photo_geometry/native_guarded_divider_width.py` | 从四道独立原图分隔的接面量取两个完整照片宽度，供共有原生尺寸检查 |
| `photo_geometry/native_guarded_divider_scenes.py` | 同图两道实测分隔内的原生三区场景及全部历史变体的边界反证输入 |
| `photo_geometry/native_aperture_rim.py`、`native_guarded_raster_height.py`、`native_guarded_scene_aperture.py`、`native_guarded_optical_coverage.py` | 真实同照片上下接面、逐原测线画面归属及完整可见范围的独立核验 |
| `photo_geometry/native_connected_optical_terminals.py` | 连续扫描轨、真实原图外域和已有片基双面之间的端部连接 |
| `photo_geometry/native_rim_membership.py` | 用端格成对原接点或完整分区的原图格反证全图短边的条件归属，重放反证测线 |
| `photo_geometry/native_scoped_optical_coverage.py` | 原生照片域内的双侧扫描轨、逐原列有符号外域、固定窗口保护复算 |
| `photo_geometry/sequence_connection_model.py`、`sequence_connections.py`、`sequence_signal_enclosure.py` | 原生长轴父集合的独立密集连接、完整信号包络、共同物理域、局部保护与分阶段资源；不新增角色、照片序号或终端权限 |
| `photo_geometry/sequence_polarity_model.py`、`sequence_polarity_views.py`、`sequence_raw_groups.py` | 固定极性原生视图、完整原始成员及失败账本、共享测点和材料别名的相关性；保留原 native 几何，不授予角色或序号 |
| `photo_geometry/corridors.py` | 候选无关 top/bottom 与完整 `W/pitch` sequence 查询走廊 |
| `photo_geometry/registered_*.py`、`observations.py`、`separator_*.py` | 一次性 measurement、role-free edge 与 material band |
| `photo_geometry/cross_height_transition_measurement.py`、`broad_material_transition_measurement.py`、`broad_material_association.py` | 同一 registered baseline 上的三区域局部弱信号、逐线双尺度宽缓 material 测量及有界完整关联 |
| `photo_geometry/aggregate_edge_support.py`、`aggregate_edge_work.py`、`outer_material.py` | aggregate edge 的完整联合域解析与分阶段工作、相关证据去重、完整三区域 separator pair 投影，以及最外侧窄材料带对首张 START / 末张 END 的内侧边界假设；窄带不否定外侧 edge 的独立权限 |
| `photo_geometry/template_separator_support.py` | 共享 physical edge 的 separator band connected component、唯一相关 evidence group、source-wide pair 原子角色权限与 typed component failure；不读取像素或选择 placement |
| `photo_geometry/template_contact.py` | candidate-independent `ContactEdgeObservation`：从既有 authoritative edge ledger 证明唯一共享 physical edge，不读取像素或选择 ordinal |
| `photo_geometry/native_contact_material.py` | 从独立原生片基保护和跨原峰纹理核验共享边；记录原始测量、材料连通和工作费用 |
| `photo_geometry/native_separator_rails.py` | 原分隔带双方的像素连通、同测线间距与源预算 |
| `photo_geometry/template_overlap.py` | candidate-independent `OverlapEdgePairObservation`：从既有 authoritative edge ledger 登记唯一反序 END/START pair，不读取像素或选择 ordinal |
| `photo_geometry/source_geometry.py`、`joint_axis_geometry.py` | source W/H extent、scan-scale authority 与不增加 direct provenance 的相关 interval 收紧 |
| `photo_geometry/template_frame_width.py` | canonical `SourceFrameWidthAuthority` 的可靠完整 Frame、实测连接完整 Frame 与 direct-lattice 测量；与 placement 消费分离的 W 区间、相关投影/reconciliation、单边 opposite 推导及其 topology assessment；缺失整 Frame 仍归 Grid，scope 不改变资格/runner，不重复增加 rank 或重编译 template |
| `photo_geometry/template_aspect_ratio_model.py`、`template_aspect_ratio.py` | 校准 W/H 比例的 typed authority、相关 H 推断与 direct H 物理对账 |
| `photo_geometry/template_model.py` | Sequence coordinate/evidence identity、`AdjacencyRelation` sum type、measured separator 的直接 gap identity 与相关 delta realization，以及统一 O(count) prefix |
| `photo_geometry/template_phase_model.py`、`template_phase_candidate_model.py` | phase 的 typed input/outcome、role binding、projection authority ceiling 与有界候选数值类型 |
| `photo_geometry/template_phase_observations.py`、`local_width_intervals.py` | 已登记 fact、离散 seed、单次 separator 准备、完整宽度区间索引与固定 placement 的 native-edge 局部绑定 |
| `photo_geometry/template_phase_fitting.py`、`template_phase_projection.py` | 有界 matching/连续拟合，以及同一离散 identity 的 direct-role/nominal Grid 投影重拟合 |
| `photo_geometry/template_phase_state.py`、`template_phase_competition.py` | 连续 placement identity、lineage/failure、holder/source admission 与 Contact/Overlap/Separator 初始竞争和保留 |
| `photo_geometry/template_phase_refinement.py` | local/late correction、selected-only 权限、placement-bound source-W 消费、最终 lattice 合同与两份 retained fit 的最终邻接重放 |
| `photo_geometry/template_phase.py`、`template_pitch.py`、`template_residual.py` | 跨 pass receipt/carry、pre-local proposal provenance 与 adjacency/finalization 编排，以及 source pitch/residual |
| `photo_geometry/template_terminal_review.py` | 两份同证据、错开一格的人工检查方案的首末格复核与共同宽度约束 |
| `photo_geometry/template_terminal_sequence.py` | 两套错开一格的原生分隔、截断终端和全序列画面纹理复核 |
| `photo_geometry/template_contact_gap_review.py` | 两处接触歧义的同测线明暗变化、共同宽度及原排列复核 |
| `photo_geometry/template_direct_role_authority.py` | 每个 bounded phase candidate 与最终已选 START/END 的 native-coordinate 权限证明及共享 evidence ledger |
| `photo_geometry/template_direct_role_aperture_domain.py` | partial-height separator role 在全部可行 cross 状态中的两侧 aperture-domain containment；不读取像素或创建 placement |
| `photo_geometry/template_lattice_authority.py` | `(phase, W, pitch)` 的全部 retained direct 约束矩阵、native coordinate interval 与独立 rank 闭合证明；只证明全局未知量是否闭合，不消费、选择或重登记 canonical source W |
| `photo_geometry/template_adjacency_coverage.py` | selected adjacency 合法走廊到既有 query/trace/coordinate 的覆盖证明 |
| `photo_geometry/template_adjacency_topology.py` | 每份解释自身的 continuity ledger、Contact/Overlap 与唯一注册伙伴的条件 ordinal 关联证明；不读取像素、补 phase anchor 或重新选择 placement |
| `photo_geometry/native_overlap_partner.py` | 原图分区对未绑定重叠伙伴的完整位置投影、照片角色反证和工作量 |
| `photo_geometry/template_outer_frame_authority.py` | 带 Grid 推断时首尾输出 Frame 的直接长轴角色证明 |
| `photo_geometry/template_alignment_diagnostic.py` | theoretical-vs-observed residual 的只读诊断 |
| `photo_geometry/interval_math.py`、`template_cross*.py`、`template_cross_support.py` | 共享 interval 运算、source H 校准、局部 top/bottom 方向闭合、typed producer bound 与 enclosing support；`template_cross_longitudinal.py` 独占完整长轴投影 authority，`template_cross_review.py` 仅拥有单侧 Review recipe 与统计 H 分类 |
| `photo_geometry/template_native_cross_direction_model.py`、`template_native_cross_directions.py` | 同照片各自完整获权原生边的全跨度有序证明与父几何／费用重放；不合成共同方向或授予其它权限 |
| `photo_geometry/template_cross_output_membership.py` | 全图与严格局部入口共用的完整 enclosing 输出成员谓词；原登记完整性和最终几何／预算仍由调用 owner 核验 |
| `photo_geometry/template_enclosing_support_aperture.py` | selected unique enclosing support 内的黄金校准 aperture-center authority、精确 observation-set provenance、物理 containment 交集与 typed conflict；rank 0，不选 geometry |
| `photo_geometry/template_placement.py`、`template_selection.py` | source-axis frame 的一次 compose、显式 overlap 的 cross-support 去重，以及 proposal 之后的离散 eligibility/winner/runner |
| `photo_geometry/template_acceptability_features.py` | 已有 placement 的冻结数值特征、单位、missingness 与 provenance；不求解几何、计算预算、评分或批准 |
| `photo_geometry/template_holder_fill.py` | selected PhotoGroupOuter 与 W-only fill assessment |
| `photo_geometry/content_*.py` | 最终固定窗口的实际 polygon 上的二维 negative veto |
| `photo_geometry/template_feasible_geometry.py` | 任一已 compose placement 的低维联合可行集合与 footprint projection；resolved 或第 7 节允许的逐假设 global-lattice direct constraint 在此唯一参与联合投影，不决定 eligibility |
| `photo_geometry/template_output.py`、`output_model.py` | JointPlacementEnvelope、实际 sequence constraint basis/identity、固定 source W/H 身份、完整 mandatory、固定 requested、source clipping 与可见内容包含；enclosing risk 只作诊断 |
| `photo_geometry/template_output_qualification.py` | 原样解释的本人 W/H／Cross、准入、native／Grid、输出和预算归属纯核验；缺证不能由空 gaps 取得几何资格，不替代内容、完整竞争或自动 Gate |
| `photo_geometry/template_current_output.py` | 普通 primary 实际初始输入的保留、本次独立几何核验与同一编译余额预检；只消费已物化输出，不重建历史解释或选择 winner |
| `photo_geometry/template_runtime_model.py`、`detector.py` | `TemplatePlacementProposal` / `TemplateSourceProposal`、eligibility/selection handoff 与顶层编排；proposal 不授权正式输出 |
| `photo_geometry/template_retained_proposal_capacity.py`、`source_native_size_review.py` | 原三十五份总保留容量内的身份计数、独立单 parent 尺寸 recipe、准入及原生保护／工作重放；不驱逐原提案或授予自动权限 |
| `photo_geometry/native_member_review.py` | 原完整 Common 中覆盖全部 requested slots 的已有原生成员引用、独立自身预算、空余容量与原工作池核验；仅供 Review，不复制几何或参与自动选择 |
| `photo_geometry/native_inferred_rim.py` | 人工检查首选中推算短边的原峰对、逐格追加保护及工作上限 |
| `photo_geometry/native_leader_review.py`、`native_guarded_leader.py` | 人工检查首选的片头、实测分隔、共同宽度相容性、逐格长轴保护和原预算 |
| `photo_geometry/native_guarded_terminal_width.py` | 弯曲片头、两道独立分隔与片尾原始暗带的首末格独立量宽 |
| `photo_geometry/native_guarded_terminal_height.py` | 从末张上下扫描轨、连通片基和双尺度内接面独立量高 |
| `photo_geometry/native_guarded_terminal_exterior.py`、`template_terminal_exterior.py` | 同列宽度与完整扫描前缀核对、逐成员扫描外缘反证、实测照片高度与原保护范围重建 |
| `photo_geometry/review_long_window.py` | 仅供人工检查的同序号原生保护合并和固定长轴窗口复核 |
| `photo_geometry/template_source_domain.py` | 已登记 lane 与真实 TIFF 外缘的 phase 源域及终端截断判定；不授予裁切权限 |
| `photo_geometry/template_native_retention.py`、`template_source_clipped.py` | 从既有 projection 记录按十二个原生依据/端点类与六个源截断类保留完整解释及分类工作量 |
| `photo_geometry/template_projection_input_review.py` | 原三十份 Review 空位内的原 projection input 选择、完整 member 来源与纯 metadata 工作／存储 receipt |
| `photo_geometry/template_intrinsic_review_refit.py`、`template_phase_review.py` | 原 compose 失败后的单次固定 intrinsic 重拟合、完整反证、独立初始 source/Cross Review 上下文与有界物化；不参与 canonical competition 或 Gate |
| `photo_geometry/template_phase_membership.py`、`template_phase_output.py` | 完整 producer 成员、独立 W/H/Cross 资格、完整共同窗口以及独立共同输出身份；原相位竞争保持 |
| `photo_geometry/template_initial_projection.py` | 首次原图核验的同源条件、原成员身份和额外工作量 |
| `photo_geometry/template_strip_completion.py` | 内格原生边归属、两道分隔的联合复查、局部补边与费用 |
| `photo_geometry/template_strip_end.py`、`native_first_strip_scene.py` | 同一片基分隔的原峰对应、首格画面连通与已退出末边反证 |
| `photo_geometry/native_strip_scan.py`、`native_exterior_strip.py`、`template_strip_output.py` | 长片头整幅扫描、片头背景贯通、局部可见边与上下接面的关联、各排列的旧边及原投影保护 |
| `photo_geometry/template_local_protection.py` | 逐角色重建局部实边绑定前后的格点搜索副本，复核放置身份与历史实边义务 |
| `photo_geometry/native_strip_rim.py`、`native_strip_end.py` | 双尺度片基接点、内格实测高度、片头独立屏障和片尾连续画面 |
| `photo_geometry/template_guarded_phase_output.py` | 独立原分区保护、全部历史成员各自的完整短轴外框及逐组合预算的共同固定窗口 |
| `photo_geometry/native_aperture_compartments.py`、`native_compartment_work.py` | 原 TIFF 分隔、终端与照片分区的独立关联；完整来源工作和继续存活的测量记账 |
| `photo_geometry/native_aperture_raster.py`、`native_aperture_terminals.py`、`native_material_direct_rails.py` | 直接观察的片带末端、局部片基与两侧外缘、原分隔双边实测关联 |
| `photo_geometry/native_stock_color_index.py` | 以原片基全部色域平面的最不利端点证明可复用的 RGB 整数区间 |
| `photo_geometry/native_optical_exterior.py` | 已测分隔的双侧光学接点、原图外部色域及共同窗口短轴保护 |
| `photo_geometry/native_optical_topology.py`、`native_signed_stock_front.py`、`native_optical_column_proof.py` | 实测墙与推导边的邻接、原片基端面、局部画面归属及逐列扫描外缘复核 |
| `photo_geometry/native_interior_separator.py` | 独立片基和两侧原场景对暗分隔候选起始边的反证 |
| `photo_geometry/native_optical_compartments.py`、`native_optical_stock_origin.py`、`native_optical_terminal_collar.py` | 从原图独立片基供样、分隔、原片带端部与双侧外缘建立逐照片完整保护 |
| `photo_geometry/native_raster_guarded_partition.py`、`native_raster_raw_guards.py`、`native_guarded_material_faces.py`、`native_ordinal_role_evidence.py` | 原分隔读区、完整外缘及单格确切场景归属，独立核验历史角色与照片序号 |
| `photo_geometry/native_guarded_opposite_face.py` | 单侧分隔与相邻照片反向绑定的原测线反证 |
| `photo_geometry/native_connected_stock_face.py` | 复测单面分隔的连续接点、独立原始光谱和全测线物理直线域 |
| `photo_geometry/native_guarded_source_protection.py` | 已独立界定的逐格原场景、扫描前沿和全部同侧登记接面的完整原图保护 |
| `photo_geometry/native_guarded_contour.py` | 沿贯通分隔的实际轮廓复核对面接点、原生边和窄带颜色，保留原图读数 |
| `photo_geometry/native_guarded_face_projection.py` | 核对完整接面与原峰的同线约束、分隔两侧归属和测线间及端部的方向保护 |
| `photo_geometry/native_guarded_flanks.py` | 按每条测线保留全部错开的峰，核实过渡带两侧的原色及可收窄范围 |
| `photo_geometry/native_curved_aperture.py` | 双尺度透光过渡、不透光引片与原场景的原图连通测量、逐列接面范围和可回放费用 |
| `photo_geometry/native_frame_rails.py` | 由两条原登记分隔边限定的双尺度原图读区、逐照片采样外包及局部接面归属 |
| `photo_geometry/native_leading_role_front.py` | 同源竞争原峰的前导片基与照片接面、独立 START 角色反证 |
| `photo_geometry/template_phase_native_output.py`、`template_cross_numeric_reuse.py` | 历史成员自己的原生域与完整输入核对、同源完整数值复用、独立逐照片输出资格；不借用当前解释权限或选择历史解释 |
| `photo_geometry/template_member_numeric_work.py`、`template_cross_numeric_work.py`、`template_photo_frame_output_work.py` | 条件原生输出的实际比较、构造／验证／窗口循环与临时内存预留，沿用原历史工作池 |
| `photo_geometry/template_member_refutation.py` | 归约本成员的明确原生物理反证；保留完整记录，解除具名条件解释的共同窗口义务；不将缺证当排除或选择 winner |
| `photo_geometry/template_projection_snapshots.py`、`projection_snapshot_context.py` | 在原 source 额度内保留终止前已算数值状态及其来源账目；仅供原物理 owner 独立复核，不授予反证或输出权限 |
| `photo_geometry/template_common_source_size.py` | 全部具名成员共同认可的原生完整 pair、独立直接 H、共同固定尺寸及逐成员条件尺寸对账；不改写成员自身几何 |
| `photo_geometry/template_gate.py` | selected-only CandidateGate facts；不生成、选择或删除 proposal |
| `x5crop/detection/output_deskew.py` | approved-only 6–24 trace、role-free、candidate-independent 的可选输出角度 observation |
| `x5crop/detection/decision/`、`final/` | 最终决定、Decision 后 deskew assessment 与 approved geometry exposure |
| `x5crop/report/` | compact production report 与 development facts 的生成 |
| `x5crop/debug/` | 只读诊断 facts 与面板 |
| `x5crop/io/`、`export/`、`output/` | TIFF domain、affine sampling、metadata 与原子发布 |
| `tools/verify`、`tools/regression/` | 唯一验证入口、外部 report validator、方向性黄金验收与 accuracy/diagnostic/performance/platform 分层证据 |
| `tools/regression/report_sequence_validation.py`、`report_value_validation.py` | 独立 sequence/topology/width 检查与纯值检查；主 report validator 单向调用，全部 leaf 纳入 comparator 来源身份 |
| `tools/regression/photo_domain_support_validation.py` | 原生照片范围证明的外部角色对账、完整原输入和整批资格重放；纳入 comparator 来源身份 |
| `tools/regression/native_coverage_retention_validation.py` | 普通报告覆盖保全的原三查询来源、全部登记副本及原 producer 重放；不在生产检测中重新拟合 |
| `tools/regression/photo_frame_output_validation.py`、`photo_frame_report_validation.py` | 原 lane 事实与逐照片完整集合、原 H／count、独立 outer、实际窗口／预算／工作逐项重放；纳入 comparator 来源身份 |
| `tools/regression/cross_retention.py` | 同源现行开发报告之间的 base Cross 原始测量与解释保留审计；不进入 Runtime、Gate 或黄金 verdict |
| `tools/manual_annotation/` | source-SHA-bound 的本地 proposal、原 TIFF 有界精修、原图坐标人工审核与最内侧可接受裁切基准冻结；不进入 production 或 release |

人工标注器的 canonical record 按 source SHA 聚合：两条共享短轴边和一个物理 `boundary_pool` 只保存
一次；每个显式 count task 分别保存 `slots` 与只读派生的 `adjacencies`。最大 count 定义物理 Frame
集合，其它 task 只能按长轴顺序引用子集。共用 end/start line ID 为 `contact`，独立边反序为
`overlap`，空 slot 邻接为 `not_applicable`，其余为 `separator`。

只有 `blank_exposure` 使用 `reference_geometry: not_applicable`；它仍占显式 count，但没有人工
start/end 或 accuracy polygon。其它 Frame 必须有 `boundary_pair`。同一物理 Frame 在各 count task 中
必须共享 `slot_kind`。只有 `source_truncated` 可让物理 Frame 越出 TIFF；冻结 polygon 为物理 Frame 与
raster 像素单元域 `[-0.5,extent-0.5]` 的交集，坐标仍以整数像素中心表示；
源外区域不参与黄金包含。若物理 polygon 没有实际越界，则
`source_truncated` 标签本身不能通过确认。Orientation 只做可逆显示，持久化始终使用原 TIFF 坐标。

机器拟合、红线导入、有界 JPG 与原 TIFF 窄带精修都只有 proposal 权限。精修不得改变证据基础、物理
identity、task mapping、Frame 语义或相邻关系；只有用户完成原生像素审核并明确确认，记录才成为不可变
`user_confirmed` 基线。确认记录冻结 task-level nominal/challenge 角色与原因，accuracy 会从冻结证据
重新推导核对；确认本身不改写 tracked cohort。完整操作见
[MANUAL_ANNOTATION.md](MANUAL_ANNOTATION.md)。

漏光、小角与正负片只形成校准分层，不产生 ignore mask、whitelist、样片阈值或 runtime 分支。若通用
二维 content 证据仍可靠越过最终 footprint，`content_veto` 让整张 source 进入 `needs_review` 才是
安全行为。

## 14. 验证边界

- 每一次外部报告核验和每一项黄金任务分别建立独立的 `source_identity_scope`。同一份报告内，
  相同物理键仍对应同一编号，原图复测独立重建这些编号。进程复用、任务顺序、失败和嵌套验证都不能
  让另一份原图占用本次编号。保留身份、原读数、共同切点及费用的逐项比较。

- `x5crop_fixed_output_directional_minimum_acceptable_crop_v2` 是全部当前与以后用户确认黄金共用的
  accuracy 合同。用户确认 polygon 是尽量贴近该 source 真实有效成像边界的最内侧可接受无 bleed
  基准，基本可视为该 source 的 aperture 尺寸；它仍不是实验室级绝对测量，也不限定 detector 只能产生
  一个逐像素相同的答案。
- 黄金比较是方向性的：`approved_auto` 的正式 `required_source_footprint` 必须完整包含确认
  polygon，边、角点或亚像素位置不得向其内侧越界；任一违例都是危险自动批准。Development diagnostic
  还用同一规则分别检查 pre-Gate proposal 与 eligible candidate，以定位生成、资格和决定三个阶段的根因；
  Review proposal/candidate 的偏差不产生正式输出，因此不能称为用户层危险批准。几何 epsilon 只吸收浮点计算
  误差。每份输出还须携带一致的 source 固定尺寸身份，requested 必须是源轴对齐的四角矩形，
  尺寸严格对应本格联合长短轴跨度，受标定、旋转取整预留和逐轴保护上限约束。缺失或篡改
  元数据、借用其他格位的尺寸均失败。报告从完整物理证据重放窗口，保留提案逐份重算尺寸和预算后再与
  黄金比较。原始测量预算和实际窗口预算必须同时通过。汇总按原成员编号逐格核对完整窗口证明、
  整源共同标定、本格可见保护、附加提示、否决专用成员的位置基准及最小过片跨度。缺证明不得计为合格方案。光学分区另要求整组
  定尺后仍满足原来的邻照间隔。成片构图仅作诊断，不能修改人工边界、批准资格或照片序号。
- `tools/regression/gold_composition.py` 使用实际导出框的像素单元边界、纠偏变换和采样权限，
  只在四条边可直接核对时统计各边两端留白、相对偏差、画面占比和面积等效留边。
  四边达标要求所有端点留白均在 0 至 3% 内。等效达标另算。汇总画面外面积、单边两端均值的
  最大值、全部端点的最大值，并按成片左右和上下分别比较对边均值。邻照只计可核对的
  相邻格，同时记录总面积和扣除真实重叠后的面积。单列空格、推算、残缺、截断及不可比项。
- 黄金记录 v81 的 `photo_composition[].source_target` 仅用于原图几何诊断。以正式输出格序、
  原提案几何编号和成员预算顺序相互核对。按 `width_axis` 区分排列和跨片轴。每轴取基准尺寸的
  1.06 倍为 D，源长为 L。分别对人工画面、画面与最终可见强制保护及 `WindowGuard` 的并集
  [a,b] 检验可行起点区间 `[max(−0.5,b−D), min(a,L−0.5−D)]`，再以 min(D,L) 检验允许更窄
  时的可行性。扫描本身短于目标单列。这些比较不代表通过定位、源外保护、通道、竞争、纠偏或取整。
  不可据此修改正式坐标、保护、权限或风险预算。
  - 超限时分两组独立统计。`limiting_protection` 将各原成员可见保护投影与最终强制保护投影
    取交，区分至少一份成员单独超限、合并才超限、额外保护超限及加人工画面后才超限。
    投影交集只表示该轴仍有多宽，不能证明成员在二维空间的实际归属。
  - `limiting_stage` 另查各成员原可行域的可见投影。区分单份、合并、再加人工画面、
    最后加入保护才超限的情形。任何成员无可见可行域时单列。可行域能放入但未覆盖人工画面的
    轴另计，不能由此判定保护多余。两组数不可相加。
  - `source_clearance_px` 按原轴起末两侧分别给出可行域、可见强制保护、并入额外限制后和
    最终源窗相对人工画面的有符号距离。负值表示这一层未包全该侧。后三层分别汇总缺口照片数和
    最大缺口。保护层缺口与真实裁损分开记录，不能用纠偏后的整数外扩掩盖源窗越界。
  - 黄金汇总 v83 的 `photo_composition` 和 `photo_composition_by_format` 分别按全体及各画幅
    提供上述几何比较和实际成片统计。任一对边均值相差超过
    2 个百分点、单侧均值超过 5% 均按每张最多一次计数，只用于观察偏边和宽边。空白与不可比格
    保留原格号，不进入可测分母。首选、邻照和构图诊断均不参与发布门槛。
- 验收对象是最终可直接使用的逐格固定裁切：对应正确、不漏格或重复格，完整保护人工确认画面，
  满足固定尺寸、源域、运行时权限和风险预算。内部边界角色不必与人工命名一致；人工确认的接触照片
  可以由同一物理边界承担前一格 END 与后一格 START，不能仅因角色复用判错。人工确认不成为 Runtime
  输入，任何 source 是否接触仍须依据实际证据判断。
  多种仍有证据支持的解释若能由同一合规输出完整覆盖，可以保留解释差异；必须核验完整竞争集合及
  每个成员自身的尺寸和权限。第 10 节的共同 H 和原图独立分区的共同 phase 输出均在完整权限成立后
  进入原自动批准流程。单个分隔、单个历史作用域或部分照片窗口不取得整源资格。
  角色修正、识别精修、新特征或搜索自由度只在改善最终输出或安全依据时实施；已直接可用的样片继续
  回归，不以内部解释唯一或每条检测线与人工一致作为额外完成条件。
- 人工 line、polygon 与 `source_truncated` 交集始终以原 TIFF 坐标持久化；Runtime footprint 使用
  Orientation-normalized canonical 坐标。`tools/regression/gold_geometry.py` 是验收映射的唯一 owner，必须
  用冻结的 `raw_to_canonical` affine 将全部人工几何恰好转换一次，再进行 proposal、candidate 或正式输出
  比较。源截断 polygon 可能不是四边形；真实人工 boundary line 确定物理轴与逐侧权限，不能按 polygon
  顶点序号猜测 START/END/TOP/BOTTOM。对每个有人工几何的格位，先验证同一序号的实际源内裁切与
  确认 polygon 有正面积交集。沿两个凸多边形的全部非零边法向分别检查投影，只有接点、共边或
  外接矩形相交均不够。不设覆盖率下限，不把人工估计边升级为保护边，也不从相邻格借用画面。
  黄金分析 record v69 的 `has_frame_overlap` 独立记录这一结果，summary v71 的危险逐格诊断和同源
  不同格数比较同时检查对应关系与逐侧保护。完整包含确认 polygon 时，各种权限组合均通过向内检查；否则
  逐条检查属于受保护侧的输出边半平面是否包含全部实际确认顶点，且每个受保护侧都必须实际参与检查。
  未裁剪的人工物理线可以延伸到 TIFF 外，不能因此要求输出超出已冻结的源内 polygon。判定与逐侧诊断
  使用同一检查，不修改确认坐标、不补齐源外内容，也不增加亚像素容差。
- 黄金分析的 `reference_frame_ordinals` 保存每项已确认边界对的原格号，空白且无边界对的格位不参与配对。
  按源 SHA 与边界对核对同一照片在各格数下的序号、首选与正式候选的对应关系、越界侧及逐侧扩展差。
  以格数最少的任务为序号差的记录原点，缺少方案记为空值。相同照片在多个任务中均有越界也计入
  `count_variant_shared_frame_unsafe_counts`，每种方案每张共同照片只计一次。各任务仍独立判定，
  差值不作容差，不要求各格数共用裁切位置，也不将跨任务比较回传到运行时。
- 逐帧黄金诊断的 `inward_failure_witnesses` 保留失败输出边、边长、越界确认顶点及有符号垂距；
  索引从零开始，退化半平面或缺失受保护侧分别记录原因。逐侧失败描述最终 footprint 的保护情况，
  不直接标注真实接触检测误差；另一轴偏移也可能令被归到 H 的短角边失败。短边仍参与原有包含检查，
  垂距仅用于解释，不作为新增容差。人工黄金线指导离线接触搜索，不是精确到 1 px 的接触真值。
- 源域表示与采样分开验证：每份 proposal、runner、selected 与 final footprint 的 `source_extent`
  必须等于 canonical input shape；input/runtime Orientation 由同一 raw extent/tag 复算，并与 measurement
  及 deskew transform 的 source extent 一致。Saturation 的源侧／内部 lane 分类由实际源尺寸复算，不能
  自报较小 source 把 lane 越界冒充 TIFF 截断。Final footprint 必须复用 selected geometry，采样 box 由
  同一物理 polygon 与 affine 重建。黄金仍严格比较 required polygon，不使用有额外单元余量的采样 AABB。
- 逐线 `review_basis` 决定已确认可见内容的向内包含权限：

  | 证据基础 | 向内越线 |
  |---|---|
  | `visible_content_limit` | 阻断 |
  | `human_width_estimate` | 不阻断 |
  | `directly_visible` | 阻断 |

  `directly_visible` 只表示人类从原 TIFF 的可靠像素分界确信该侧是真实内容边缘；分界可以很淡、很短，
  不必覆盖完整 H。它不建立 detector edge/trace 命中、observation identity、证据长度、强度或逐像素坐标
  相等要求。比较只检查 candidate 或正式 `required_source_footprint` 是否满足上表对应的方向性几何
  合同；检测机制不同但最终安全裁切合格时仍通过。
  `visible_content_limit` 是残缺曝光中仍可见内容的最内侧安全保护线：裁切进入该线以内会丢失可见内容，
  必须阻断；线外没有可见内容证据，实际向外距离仅作诊断。
  `human_width_estimate` 由同一 source 中其它直接可见边界所确定的一致 Frame 宽度推算；它仍不是该侧
  的直接像素观察，线内、线外均不产生 accuracy verdict。没有足够一致的可见 Frame 宽度时保持未分类，
  不制造估计线。
  同一 Frame 的其它边仍逐侧独立生效，不能因一侧豁免整格或整张 source。以上权限只属于黄金 accuracy
  比较，不放宽 Runtime 的 source 内安全、format/count、Gate、TIFF 或正式输出合同。`origin` 只记录
  坐标来源，`review_basis` 独立记录证据基础；人工移动或冻结不能改写已经声明的证据基础。
- 几何 accuracy 只比较带 `boundary_pair` reference 的 Frame ordinal。`blank_exposure` 的
  `not_applicable` 表示没有人工内容边界，不是通配框、估计框或放行特例；它不减少 Runtime count，
  也不改变模板、源内安全和整张 source 决策合同。
- 上述固定尺寸和内容包含合同不因 `boundary_use` 改变；enclosing 的物理 support 搜索上限
  不代替最终固定窗口，也不再附加黄金逐侧实际外扩上限。
- Nominal 的能力目标是安全自动批准；challenge 不预设终态，安全 `approved_auto` 与安全
  `needs_review` 都是合格结果，前者单独记录为能力发现。角色在运行 detector 前按 evaluation task 的
  证据充分性冻结，不读取 detector 输出，也不进入 runtime：只要人工确认的直接证据与
  format/count/template 能产生通过直接可用风险准入的 placement 与 footprint，即使存在残缺曝光、源截断、
  空 slot 或 `visible_content_limit`，仍可属于 nominal；这些标签本身不是 challenge 原因。
  只有必要边界权限缺失、竞争 placement 的风险尚不能可靠区分、可用性准入缺少足够依据、未知必需 Frame、
  contact/overlap，或异常数量超出当前固定模板合同等事实使自动安全结论不可靠时，才属于 challenge。
  长轴直接证据还必须满足逐 task 的结构预算。只统计拥有 `boundary_pair` 的非空 Frame，并将
  `visible_content_limit` 与 `human_width_estimate` 计为非直接可见边界；按唯一物理 boundary identity
  计数，contact 共用线不得重复。满足任一条件即为 challenge：某个 Frame 的 start/end 均非直接可见且
  另一 Frame 还有另一条非直接可见边界；`count <= 3` 且非直接可见边界不少于 2 条；`count > 3` 且
  不少于 4 条；或 count 小于 format 最大完整格数、人工照片组在 source 长轴两侧都明确空余至少一个
  固定 W，且首张 START 与末张 END 不是两条都直接可见。最后一种事实命名为
  `two_sided_floating_partial_sequence`：它从确认前的 source extent、format W 与物理 outer 推导，不读取
  detector 输出，也不复用 selection 后的 `HolderFillAssessment`。两端 outer 都直接可见的内部短片条
  仍为 nominal。单个标签或低于预算的分散估计不自动降级，未分类线仍由必要边界权限缺失单独阻断。
  角色不能在观察失败后修改，也不能成为样片 whitelist。
  标注器按该合同逐 task 派生并展示角色，不提供人工切换；同一 source 的任一 task 为 challenge 时，
  source 队列归入 challenge，同时保留各 count task 的独立角色与原因。
  不存在 eligible candidate 的 Review 记录为 candidate `not_available`；已经形成的 proposal 仍独立比较，
  只有真正未生成完整 footprint 时才记录 proposal `not_available`，不得伪造几何 verdict。Cosmetic deskew
  精度不阻断黄金，affine polygon envelope 与 TIFF 安全合同仍阻断。
- Development 验证分开报告五个维度：proposal 覆盖与 pre-Gate 几何、candidate eligibility 与几何、
  `unsafe_approved_auto`、nominal 自动覆盖，以及 challenge capability。决定分布、proposal/candidate 偏差、
  自动覆盖与安全准确性不得合并为单一“准确率”。危险自动批准须为零。诊断发现危险时须完整列出样片、
  错误边界和根因，并把结果明确标为未达到 release detection gate；不得隐藏、改角色或提前删除 proposal。
  所有合法、受支持的黄金 task 应形成完整 proposal 并接受 pre-Gate 黄金比较。Review 按实际输出风险与
  尚待证明的内部解释差异分组，优先审计已有几何合格、预算通过的方案为何未被可靠选中或批准；不能
  先假定歧义阻断多余。研发优先跟踪基础任务的安全自动批准、剩余人工、实际 TIFF 写出与回读、
  合格提案覆盖、危险批准和正式耗时。首选位置与逐格偏差仅供内部诊断，保留全部回归记录，
  不设正确率目标或发布门槛。优先处理会影响输出、人工复核可用性或安全证据的偏差。有共同
  根因证据且通往已确认合同的暂时回退可以保留，不要求每次改动立即净增覆盖。候选覆盖和测试通过
  不替代发布能力。证据不足不能提前终止 proposal，也不能为了观察错误绕过 Runtime Gate。
  `retained_placement_gold.safe_and_budget_passed` 只统计同一份完整提案同时满足黄金几何安全及全部 slot
  预算通过的 task；分别按 source SHA 去重，并按冻结 cohort role 列出自动／Review 分布和待审 task。
  多份安全提案只贡献一个 task；安全但预算失败与不安全但预算通过的两份提案不能拼成合格结果。
  该离线统计不授予 Runtime 自动资格。发布另独立要求全部合法、受支持的黄金 task 均有至少一份上述
  合格提案；`qualifying_proposal_coverage_complete`、`qualifying_proposal_missing_task_ids` 与
  `qualifying_proposal_covered_task_count` 分别报告覆盖是否完整、缺失任务与已覆盖数。分析失败的任务
  不贡献覆盖，即使其残留记录看起来有提案；challenge 的 Review 终态不能代替这项提案覆盖要求。
- 检测能力发布底线是全部合法、受支持的 development task 都有同一份安全且预算通过的完整提案、
  nominal 全部安全 `approved_auto`，全部角色 `unsafe_approved_auto = 0`；challenge 的安全 auto 是能力发现，
  安全 review 同样合格，但不能替代提案覆盖或 nominal 自动覆盖。未来建立 sealed cohort 后，其 nominal
  也必须全部安全自动通过。不得把失败 nominal 改成
  challenge、放宽黄金合同或隐藏 runner 来达标。
- 工程发布底线独立检查正式 24-source mean `<= 5s`、TIFF/metadata、安装、Apple Silicon macOS、Intel
  macOS、Windows x64 三目标、打包以及 Hook/CI。检测能力与工程能力不得合并成一个模糊的“发布通过”。
- 受跟踪的 `development_diagnostic` cohort 只证明不崩溃、工作量有界、报告闭合和 TIFF 工程合同，
  不证明几何正确或未见来源泛化。
- 黄金 reference 只有一个 source-SHA-bound 权威集合；人工确认只授予 reference，不自动决定 evaluation
  partition。当前 `development_gold.jsonl` 是已经查看并用于调试的开发集。集合被重置或没有当前开发
  确认时，development gold 明确报告 `calibration is incomplete`，不读取旧确认、旧 JPG 或历史 cohort
  回退。`tools.regression.gold_cohort` 是当前 development 确认汇总到 tracked cohort 的唯一生成入口：
  逐一复核 source、确认快照、审阅 artifact、task identity、format、count、角色和 geometry digest，且
  不由标注器自动触发。
- 未来新增 source 必须在查看 detector 结果前按 source SHA 固定为 development 或 sealed acceptance；
  同 SHA 的全部 count task 同分区。日常开发命令不得读取或输出 sealed 的逐样片结果，只能在里程碑生成
  aggregate receipt。显式打开 sealed source 调试后，该 source 永久转入 development，并补充新的 sealed
  source。分区共享同一 reference authority，不建立平行校准池。当前尚无 sealed cohort，
  因而不能作未见 X5 扫描的泛化或发布准确性声明；这一事实须在发布说明中披露，但不阻断首版发布。
- 生产中发现的危险自动裁切不是新的 validation partition。该 source 完成人工 reference 后永久加入
  `development_gold`，作为 incident regression 参与此后每次机制验证；同类修复必须是通用物理能力，
  不能读取 incident identity 或建立 whitelist。新的 sealed source 应随真实使用持续补充，但不要求每个
  production incident 在修复前同步取得一张 sealed source。
- 概率选择层还需要独立 calibration source，且必须在查看 scorer 输出前冻结；calibration 与 sealed
  不能互相替代。只有 feature/model/threshold、风险预算、OOD 合同和候选生成 commit 全部冻结后，才能
  运行 sealed aggregate acceptance。任何改动都使两类 receipt 同时失效；sealed 失败不得用于逐样片
  调参，打开 source 调试则按既有规则永久转入 development。
- `tools.regression.gold_analysis` 只在 development gold 上生成优化分层与 diagnostic；不进入
  runtime、Gate 或黄金 verdict。分层只读取冻结人工事实：结构正常、全部直接可见、`count >= 3` 且人工
  几何对最佳固定 `phase + pitch + W` lattice 的最大 role residual 不超过 `0.02W` 时进入基础 nominal
  分桶，其它 nominal 进入较难分桶，challenge 保持原角色。该 2% 只是优化顺序，不是 runtime 阈值、
  固定框包含规则或样片白名单。“机器是否看见”必须由每次运行的 observation/binding 事实重新生成，不能
  写回人工基线。分析结果绑定 HEAD、detector source manifest、comparator source manifest 与 development
  gold SHA，并分别记录两组路径是否与 HEAD 一致。默认 `--gate report` 只要求诊断完整，始终报告 proposal、
  candidate、危险 auto 与 root failure；即使发现危险 auto 也保留成功退出，便于开发修复，但 summary 必须写
  `result_disposition=development_only_not_release_ready`，终端必须明确显示 `DEVELOPMENT ONLY — NOT
  RELEASE READY` 与已知危险 auto 数量，不能把退出码 0 描述成验证通过或正式交付资格。`--gate release`
  只接受完整 development gold、detector/comparator source manifest 与 HEAD 一致，并硬性要求 nominal
  全部安全 `approved_auto`、全部角色 `unsafe_approved_auto = 0`、全部 task 的合格提案覆盖完整，
  以及全部 runtime calibration 的 cohort、eligibility、observation set 与登记数值
  可复算一致；`tools/verify accuracy` 薄调用同一个 release analysis owner。任何已知错误 auto 或 calibration
  drift 都使 release detection gate 失败。
  合格提案统计也包含完整 Common 输出和独立单 parent 实测尺寸 Review 自身的离线黄金和逐成员最坏
  预算结果，分别以 `common_output` 与 `source_size_review` 标签保留。显式保留的完整原生成员另以
  `native_member_review` 标签读取原 footprint 和自身预算，位于尺寸 Review 之后、唯一 Common 之前。
  各项不能借用其它提案的安全、预算或特征向量，也不进入单 placement 排序实验；缺证和失败照实
  计入。容量未准入的尺寸诊断保留在原报告中，不新增 retained label。全部记录仍受同一三十五份总上限
  约束，原单 placement／phase 子集上限保持。居中窗口以 `window_center_review` 另列在这些已有提案
  之后，只使用剩余位置，分别比较本人完整窗口和预算，不进入原生 placement 排名。该统计不授予 Runtime 权限。
  保留开发分析产物使用 `tools/verify diagnostic --gold-analysis --output-root <path>`，可用重复的
  `--sample-id` 进行专项诊断；该入口只薄调用同一 analysis owner，不复制验证或改变默认 `report` gate。
  `--workers` 可用 1–4 个独立子进程运行验证任务，默认 1。每项仍以独立临时目录运行正式 CLI，
  完整回放同一份报告，按冻结 cohort 顺序聚合；进程失败按原任务记为分析错误。同一来源的所有 count
  变体保留各自结果并按原合同汇总，发布 Gate 使用同一整集校验。类型解码器复用声明，仍校验原报告的
  全字段、类型、派生值及物理回放。黄金调试耗时与生产 24-source 性能分别验证。
  同时指定 `--keep-reports` 时，`development_reports/` 保存正式 CLI 的原始报告；通过校验的文件为
  `<sample-id>.jsonl`，校验失败时保存 `<sample-id>.invalid.jsonl` 后原样记录失败。该选项必须配合
  `--output-root`，只增加诊断产物，不改变 detector 或校验路径；无效报告不获得测量或 reference 权限。
  `tools/verify diagnostic --cross-retention --sample-id <id> --before-report <jsonl>
  --after-report <jsonl> --output <new-json>` 比较两份同源现行 development 报告。两份报告须严格验收，
  并核对当前黄金 task 的 source SHA、format/count、源文件身份、输入合同、lane 与方向；不读取人工
  几何进行选择。报告记录各自 SHA。原始点指纹保留完整数值、物理区间、原峰信号 SHA、峰组与 native
  texture，只归一化 run-local 名称和 trace ordinal；缺失 peak proof 原样保留并单独计数，数值相同不
  取得原峰身份权限。重复匹配、测量改变和未登记 trace 分别记录，不按距离补配。
  审计范围仅为 before 的非条件、至少两区域 base Cross binding；tracking、fitted、family 原子／并集、
  membership 极大并集与 base solver 分层对账，不能拼接分散节点冒充完整解释。完整 raw superset
  只证明原点保留，新增点与旧边的归属未证时不能排除旧完整状态族。即使 base solver 的 raw 集合完全
  相同，也不证明 W/H、权限、共同窗口或完整候选宇宙等价；该工具始终无物理反证与 Gate 权限。
  两份 membership 状态同时保留。既存超界可以是可对账的 Review 状态，不能据其前缀宣布全集完整。
  精确 base solver raw 保留为退出码 0；测量不可比、仅账本保留、仅 superset 或解释未表示为 1；
  输入无效为 2。Review 转 auto 且存在上述缺口时另标需保留审计，不将其等同于危险 auto。
  `gold_native_association.py` 负责离线原生关联对账：人工线先经同一 canonical 映射，逐一比较 placement、
  cross-height、broad 三份完整边账本及其全部 retained transition 物理区间，保留区间 hull 命中但完整点集
  不相容的区别；`1e-7 px` 仅用于该对账的浮点比较。另列全部原始点（含未拟合部分）、各 query 的空间
  支持分区与明确标注的跨 query 并集。原始点相容不等于同一 track，
  也不构成新增的坐标、材料或照片身份权限。`human_width_estimate` 不标为直接参考。
  同一物理边按 START／END 分别列出原始历史 fit 的所有条件序号及各成员自身输出资格；合法 Contact 的
  END(k)／START(k+1) 另列为共享角色使用，不冒充同角色序号竞争。照片边对的独立身份仍只来自人工参考，
  fit 内配对、全部查询已执行或未发现反证不能反向证明该身份。全集成员 key 必须与原 producer 完全一致，
  坐标／覆盖、跨零和未绑定 holder 终端三组缺口允许交叉，不把历史子集的数字当作全集总数。
  未启动全集输出证明分支时仍保留原始历史映射，但成员资格与共同窗口数量记为 null，并明确标注未评估，
  不能把它统计为零合格成员、窗口失败或已排除。
  `gold_spatial_incidence.py` 只消费原生 sequence 与局部精修前冻结的 `base_cross_registration`，
  不读取候选 fit、模板、候选相关 Cross 精修或人工参考，完整比较两轴原生观测支撑域：保持位置／斜率
  联合顶点，按实际 trace 端点投影，分别保留域分离、必要域重叠及物理域未保留。支撑域的 hull 重叠不证明
  trace 间的像素连接；已登记采样完全相同而连接点断开的反例必须继续拒绝同照片、终端和序号权限。
  每条记录另列 Runtime 反证集合和仍需覆盖的具名集合；该离线探针不参与上述 Runtime 反证归约。
  `gold_native_connections.py` 再从同一原始 TIFF 直接测量全部原生 sequence／base Cross 的两个 trace
  端点的原测量 kernel 邻域。查询只取原观测、冻结扫描尺度、完整位置／斜率联合域及原测量 halo，不读取
  候选、模板或人工参考；缺少联合域时使用明确标注的原区间和方向搜索界，不由模型补足物理身份。
  原生 uint16 RGB 以现有 Rec.709 owner 和一原生码值噪声下限测量，不做百分位截断。逐行 gradient、
  tone、texture 的 median／MAD 始终使用完整原图行；先合并查询所需行域，再有界批量测量，最后截取
  局部响应，禁止在小窗口内重算基线。正负极性分别保存四连通分量、原 anchor 命中及是否到达查询外沿；
  source clipping、源外 kernel 和原生像素摘要同时保留。该摘要只绑定测量区域，不授予身份。
  邻域半径就是原 halo，不覆盖两个登记 trace 之间的完整 lattice 间隔；邻域外的延续与连接保持未证实。
  新增 source 像素读取与既有像素工作合计不超过 `128 × source_pixels`；派生 mask 的邻居／anchor
  访问上界另列。全部查询先预留同一 `10 × source_pixels + 32 MiB` 临时量，超界时整组不测量，
  不公开有利前缀。批量 owner 与原单行 owner 保持逐值相同，横竖方向和局部窗口大小不改变同源响应。
  连通响应只证明信号路径；弱响应或路径在窗口内终止不能证明物理边界不存在，L 形或闭合图案也可能
  来自照片内容，不能独立证明同照片边对、真实终端或绝对序号。因此本测量保持三类权限 unavailable，
  不消费到 Runtime 或成员资格；这项限制必须与实际资格变化分别报告。
  v2 另外以冻结原 transition ID、query／轴／trace／ownership 和原选峰像素建立局部锚点；保留原极性
  与存在的完整 peak reference。只在该原像素、原极性的既有 native16 label 上读响应和是否到达原 query
  外沿，不扩窗口或改选附近强线。缺 ID、重复 ID、源域／方向不符、像素在 query 外或 kernel 不可观察时，
  明确保留原义务及 unavailable；未提供原账本与提供空账本分别记录。
  secondary 引用的极性 0 只绑定原选峰，按第 6.1 节核对原信号及单候选后，仍以 transition 实际非零
  极性读取局部响应；实际极性为 0 时保持 unavailable，不由 native16 响应补造原梯度。
  注册 gray8 与新 native16 归一化上下文不同；原像素位置命中不等于同一原峰、整条物理边界、同照片或
  真终端。四类身份 authority 均保持 unavailable，component label 只在自身 query／polarity 内有意义。
  Q／L／P／R 分别为原 measurement query、冻结 line、全部三类原 transition 和 line 原 ID 引用数，新增
  metadata 预留为 `4096+128(Q+L)+256P+512R` 次访问、`8192+1024(Q+L+P+2R)` bytes；值访问加入
  原 `128N` 总池，索引／锚点保留量加入原内存预检。先按长度预检，再建索引与读像素，失败整批不读。
  所需预留量与是否完成处理分别记录，不把失败的预留值声称为已测量工作。
  以上诊断随 development gold 绑定 source SHA 与 comparator manifest。
  它们帮助区分测量缺口与关联缺口，不改变黄金包含判据、Gate 或共同窗口资格。
  `tools/verify accuracy` 继续负责完整 release detection gate。
- 边界特征研究使用 `tools/verify diagnostic --gold-boundary-features --axes HW --output-root <new-root>`。
  黄金只限定离线窗口，不修改 reference 或参与 Runtime 选边；同 source SHA 的全部 count task 一起绑定。
  依据保留 `directly_visible`、`visible_content_limit` 与 `human_width_estimate` 的区别，平移窗口只是未裁决
  比较，不能自动标为负例。测量参数和原生像素归一化由 `tools/regression/gold_boundary_features.py` 独占。
- 同一分析按 source SHA 去重验证 runtime 物理先验，并分别统计同源与跨 source 的 W/H、separator gap、
  pitch，以及 scan-canvas/profile 和 top/bottom corridor。黄金红线是人工确认、尽量贴近该 source 真实
  有效成像边界的最内侧可接受基准，基本可作为 source aperture 的真实尺寸观测；因此它可以校准物理
  分布、format prior 和 source-level extent owner。它仍不是跨相机绝对固定常量：holder-normalized mm
  只是在名义片夹尺度上的估计，明显偏离 catalog 时必须先检查真实相机个体差异、扫描比例和 measurement
  uncertainty，不能自动判为标注错误，也不能由开发集直接晋升为未见验证证据。
- 24-source performance 只证明其绑定 commit、依赖和机器上的完整路径时间与资源；5 秒均值是
  blocking Gate，3 秒均值只是 non-blocking challenge。
- Platform 聚合必须同时收到同一 commit 的 Apple Silicon macOS、Intel macOS 与 Windows x64
  三份实机 receipt。APFS/HFS+ 与 NTFS 分别本机验证；没有独立卷时 exFAT 必须保持
  `best_effort_unverified`，不得静默升级为已验证。
  `platform_receipt.py` 的 v4 记录要求原生 64 位进程，逐平台核对真实卷类型及独立测速文件的
  摘要、机器、运行环境与提交。`platform_io.py` 按 v4 名单顺序核对六份原图的身份、方向、
  压缩、色彩配置长度、分辨率及单位。v2 结果逐格记录正式 TIFF 解码像素摘要，按原图采样域、
  最终变换和整数框重算像素并检查文件头。转人工时核对唯一原图副本摘要。首份自动批准的
  用户路径原图还须完成 Orientation 3、8 的整条路径对照。聚合时重查各行、格数与方向结果。
  Intel 开发验证包的 `required-sources.json` 按路径与 SHA 核对平台 I/O 和正式测速所需的全部原图，
  由实际验证机器从本地准备这些文件。
- `tools/install/dependency_manager.py` 的 v4 记录绑定解释器和用户包目录。只有成功安装前不存在、
  安装后由唯一 pip 发行包提供的模块才可登记卸载权限。按模块文件和 RECORD 的路径、文件号、
  修改时间及大小核对原安装。复用与升级须延续同一归属，外部替换、已有或共享包一律保留。
  旧记录或原用户目录不符时停止。卸载后用新进程复查，移除未完成时保留记录并返回失败。
  平台中的依赖检查只读。真实缺包、升级与卸载矩阵仍须在可弃置的独立环境验收。
- 合成和变形合同覆盖 coarse support 的统一边框、翻转、横竖转置和亮度/对比度，phase 的平移、缩放
  与 fractional pitch，cosmetic deskew 的可用/跳过及横竖旋转符号，轻微直线 residual、缺边、
  多处直接 wide/narrow gap、contact/overlap 的安全 auto 与安全 review、同源 count 变体、强内部假边、填充
  状态、dual lane、联合安全预算和 source-wide 事务。
- Development gold、性能、依赖、TIFF/metadata、安装、三目标平台、打包和 Hook/CI 的 release receipt
  必须绑定同一最终 commit；否则 V5 不创建 RC、tag、Release 或公开 ZIP。若已有 sealed cohort，其
  aggregate receipt 也必须绑定同一 commit。当前黄金未覆盖 `xpan`、`120-645`、`135-dual` 不阻断发布，
  但发布说明必须明确“尚无真实样片覆盖”，Runtime 不得为此建立禁用、白名单或宽松规则。
