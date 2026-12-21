# 7210 本地 Docker 与自动修复验收

后续演练已接入需求讨论快照、项目档案与独立启动复测。见[最新联调记录](PROJECT_RECORDS_7210.md)。下文保留首次导入规格的验证记录。

本机独立副本在 `D:\School\multi-agent-workflow\work\local-preview`。原 7100 服务、系统 PATH 和其他项目的 Docker 配置不变。

## 查看结果

[验收报告](http://127.0.0.1:7210/?review=TASK-RUN-29A6348D&check=3) 有“修复差异与复测”入口。[修复记录](http://127.0.0.1:7210/?repairs=eef3643873cf4bbcaad8cb841987b8e4) 展示编译错误、接口错误、补丁、复测与发布。每次演练使用独立运行号。验收包位于 `work/docker-acceptance/<运行号>/交付与验收.zip`。

1. 使用导入的个人任务管理规格与内置前后端工程，故意移除后端函数定义的冒号，把健康接口的 service 字段拼错。仅允许修复 backend/app.py，前端、测试与交付说明参与摘要核验。
2. 在真实 runner 模式下，B04 从编译器定位第一处问题。B06 在新容器判定响应与固定契约不符，触发第二次修复。规则修复无需网络或付费模型。本次没有验证模型自由编写补丁。
3. 回归测试覆盖任务增删改查、两种筛选、SQLite 持久化。独立验收比对接口，隔离容器检查测试文件完整性，验证后写回。B06 另起容器执行签名测试，绑定运行号、任务、版本、尝试与产物摘要。签名使用本次进程的临时密钥，保留校验结论，不导出密钥。
4. 通过 7210 下载 ZIP，逐文件对照修复后内容和清单。浏览器复测使用平台原有的受控启动接口，只允许与内置模板完全一致的后端在本机启动。新增测试数据、筛选、变更状态、重启后重新读取、删除本次测试行并刷新。完成后停止示例服务。

## 本机复现

在副本根目录运行以下命令。已有 7210 服务时无需重复启动。

```powershell
python -X utf8 preview.py
```

另一个终端使用同一目录。最后一条命令会新增一条独立演练运行和验收包。

```powershell
python -X utf8 preview_docker.py docker version
python -X utf8 preview_docker.py docker ps
python -X utf8 docker_delivery_demo.py
```

默认工作台仍使用 mock，只有绑定本地操作员配置的真实任务走自动修复。项目使用独立的 [QEMU](https://www.qemu.org/download/) 11.2.0 和 WHPX，运行 [Alpine Linux](https://alpinelinux.org/downloads/) 3.25.1，内含 [Docker Engine 静态二进制](https://docs.docker.com/engine/install/binaries/) 29.10.2。虚拟机最多使用 2432 MiB 内存和两个虚拟 CPU。Windows 仅开放 127.0.0.1:23761，使用[双向 TLS](https://docs.docker.com/engine/security/protect-access/)。容器不挂载宿主目录，采用受限用户、只读根目录、临时工作区、无网络、CPU 和内存限制。内核未提供交换空间限额，来宾无交换分区，已核对测试容器内存上限为 512 MiB。

引擎随本地副本按需启动，未安装系统服务。关机后虚拟机状态消失，重启 7210 会重建证书并从本机缓存加载 python:3.11-slim-bookworm。镜像 ID 为 `sha256:e484a11851bc58292c6755ef9eb188c1a21601083ad015b13b279105ff4c7d65`。Docker 二进制、虚拟机、镜像与 TLS 私钥保存在受限的 `work/docker7210`，不在 Git 中。不要公开此目录或清理整个 work 目录。单独复制 Git 仓库不会带走这些依赖、运行记录和验收包。

本轮完整运行 B02 常规测试 323 项，B06 测试 80 项，EXEC 专项 19 项，前端单测 51 项。之前因 Docker 环境缺失的六项均已通过。另有 17 项实际浏览器检查。
