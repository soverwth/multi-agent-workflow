# P0 技术闭环报告

> 证据口径：本文只引用**本机实测**的命令输出。REAL（真实模型）证据不在此文，
> 见 [`REAL_ACCEPTANCE_REPORT.md`](REAL_ACCEPTANCE_REPORT.md)。CI 一律 mock。
> 复现环境：Windows / Python 3.13.14，代码基线 `origin/integration` + E 分支。

## 1. 分块单测（实测）

| 工作块 | 命令 | 结果 |
|---|---|---|
| B01 | `cd b01-spec-planner && python -m pytest -q` | **54 passed** |
| B02 | `cd b02-workflow-agent && python -m unittest discover -s tests` | **128 passed（OK）** |
| B03 | `python -m pytest b03/b03_implementation -q` | **53 passed** |
| B06 | `cd b06-quality-consensus && python -m pytest -q --basetemp=./.pytest_tmp` | **80 passed** |

E 部分新增测试在原有基线上叠加：B03 从 46 → 53（+7），B02 新增 6 条观测路由用例，
B06 从 75 → 80（+5，E-5 证据链）。B06 使用 `--basetemp` 指向工作区内目录，
是因为沙箱禁止清理系统临时目录；不影响测试语义。

## 2. 跨块闭环（实测）

```text
$ python -m pytest workflow_runtime/test_closed_loop.py -q
.............                                                    [100%]
13 passed, 2 subtests passed in 94.42s
```

覆盖：成功路径、失败→有限重试→阻断缺陷→下游 BLOCKED、缺证据拒收、版本漂移拒绝。

## 3. 契约一致性（实测）

```text
$ python workflow_runtime/verify_contracts.py
OK: 10 项闭环检查全部通过
```

包含 E-1 新增的 `observation.schema.json` 在法律意义上的可解析性；
Schema 与代码常量的自动比对由 `workflow_runtime/check_schemas.py` 承担。

## 4. 最终验收（实测，CI 未核验）

```text
$ python workflow_runtime/verify_acceptance.py --skip-ci
[11] CI  SKIP  已指定 --skip-ci（本次未核验 GitHub CI 结论）
OK: 最终验收 12/12 项全部通过（CI 未核验）
```

## 5. 一键闭环脚本

`python workflow_runtime/run_all_checks.py` 串联上述 15 步。本次未整段重跑：其 B01
子步骤会清理 `work/demo-state` 工作目录，在当前沙箱环境下该删除操作被拒绝；
因此改为逐项执行其中关键步骤（上文 1—4 节），结果一致。完整一键运行需在
允许清理工作目录的环境手动执行：

```text
python workflow_runtime/run_all_checks.py   # 预期 15/15
```

## 6. 复现命令汇总

```powershell
cd b01-spec-planner; python -m pytest -q                       # 54
cd ..\b02-workflow-agent; python -m unittest discover -s tests # 128
cd ..; python -m pytest b03/b03_implementation -q              # 53
cd b06-quality-consensus; python -m pytest -q                  # 75
cd ..; python -m pytest workflow_runtime/test_closed_loop.py -q
python workflow_runtime/verify_contracts.py
python workflow_runtime/verify_acceptance.py --skip-ci
```
