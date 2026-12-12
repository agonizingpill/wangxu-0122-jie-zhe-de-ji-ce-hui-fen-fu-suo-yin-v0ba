# 实勘与复测签字

站里的任务名册（`roster`）对每项待验任务给出登记分和复测意见。登记分满分 100，满 90 分才自动免去外业复测。

## 登记分按工作区全称归一

`柳湾` 与 `柳湾测绘作业区` 是同一个作业区。`survey` 在计分前先把地区名归一为规范名（`domain/regions.py`），两种写法得到同一个分数 80 分——都不足 90 分，必须走实勘签字。修复前按字符串长度计分，全称得 100 分，名册上凭空多放行十二件。

## 实勘记录 `inspection`

一条实勘记录是一次已完成的旧任务核查，必须引用该任务自己已批准的变更单：

```json
{"ref": "inspection-old-v6-01", "task": "old-v6-01", "change": "change-old-v6-01", "outcome": "verified"}
```

- `outcome`：`verified`（核验无误）或 `rework`（实地返工），也接受 `无误` / `返工`。
- 记录时冻结任务的规范地区、比例尺与界点数；任务版本或变更单撤回后记录随之不可见。
- 引用别的任务的变更单会被拒绝（`foreign_change`），未批准的变更单也会被拒绝（`change_not_approved`）。

## 复测意见 `signoff`

```json
{"ref": "sign-task-v6-01", "task": "task-v6-01"}
```

意见按“同一比例尺 + 同一规范地区 + 同一界点数”的**全部在用实勘**做多数表决：

| 实勘多数 | 意见 |
|---|---|
| 核验无误多 | `免测` |
| 实地返工多，或持平 | `复测` |

持平偏向复测：少派一件就有一宗带错界入档，比多跑一趟更严重。

签字时把意见和两种错判件数一并冻结：

- `missed_rework`：漏放的返工件（应为复测却签了免测）
- `wasted_trips`：白跑的无误件（应为免测却签了复测）

站里的口径是：漏放返工件最多两件，无误件白跑最多三件。`roster` 的 `totals` 按证据档去重统计这两种错判，并给出 `within_tolerance`。

晚到的实勘会改变**下一份**意见；已签发的意见保留签字当天的意见和错判件数。`inspect-signoff` 传 `ref` 查某一版签发，传 `task` 查该任务最新一份。

## 演示

```sh
python3 -m app scenario                       # 13 件实勘 + 24 项待验任务（三档各八件）
python3 -m app call signoff --role operator --body '{"ref":"sign-1","task":"task-v6-01"}'
python3 -m app call roster --role viewer
python3 -m app call inspect-signoff --role viewer --body '{"task":"task-v6-01"}'
```
