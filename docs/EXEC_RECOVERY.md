# EXEC-01 至 EXEC-03 阻塞自动诊断与修复

## 完整 Web 交付节点超时

编排器按同一个节点依次生成后端、前端、交付说明与检查。每步有独立的模型请求时限，可在项目总览设置为 5—1200 秒。三步可能产生三次模型费用。前两步检查写入范围、入口和语法，草稿保存在交付根目录的 `.runtime/drafts/<run_id>/`，不进入源码包。最终检查通过后才写入项目，仍需原有质量门验收。

若提示请求结果未知，先在「观测与回溯」核对本次调用，并在供应商侧确认状态。接受潜在重复计费后，在「编排与执行」点击「核对后重新排队」，再点击「运行至完成」。恢复接口要求 `confirmed_timeout_attempt` 与当前尝试编号一致，并核对调用记录、上游文件摘要及目标路径。已有交付文件时会拒绝覆盖。重新运行时仅复用输入、计划及草稿摘要匹配且重新校验通过的步骤。旧版运行没有分步草稿，首次恢复从后端开始。

## 执行路径

B02 使用 runner 模式派发任务。受信操作员在 work/repair-bindings/<run_id>/<task_id>.json 绑定项目，配置包含 plan_version 和 case_ids（计划测试编号映射到 test 或 accept）。未绑定任务继续走原执行器。仅在审核源码外发范围后启用 allow_model。模型模式使用平台客户端，调用失败不回退规则。默认需要人工审核模型补丁。allow_auto_source 仅用于明确授权范围。

- EXEC-01 在故障记录中保留分类、阶段、证据、恢复动作及预算。确认未发送可限次重试，结果未知时暂停，须核对本地记录和供应商结果。没有供应商自动核单。
- EXEC-02 通过源码版本、补丁摘要、SQLite 修订及项目锁控制重复执行。最多三次修复，最长 900 秒，任务预算可缩短。候选在 Docker 内安装、构建、启动和测试，B06 在新容器复验回归、测试文件及接口结果。通过后才写回，失败保留基线。
- EXEC-03 确认绑定运行、任务、配置、源码版本及补丁。令牌最多有效 300 秒。打开 /?repairs 查看差异。运行 python -m backend.repair_job PROFILE --resume ID 获取待确认令牌，核对后通过面板或 --approve TOKEN、--reject TOKEN 处理。令牌不扩大写入和网络权限。风险识别并不覆盖所有业务语义。

## 复现

使用 Python 3.12 以上、Node.js 22 以上及 Linux Docker。测试样例、执行配置和 JDK 17 镜像 ID 在 `b02-workflow-agent/tests/fixtures/repair/`，脚本把运行副本写入 `work/repair-validation/`。提前缓存并核对样例指定的 Python、Node、Corretto 固定镜像。B06_DOCKER_IMAGE 应为本机可信 Python 镜像完整 sha256 ID。缺少镜像时禁止回退宿主机。以下命令在 b02-workflow-agent 中执行。先在 frontend 下执行 npm ci 和 npm run build。

~~~text
python -m pytest -v tests/live_exec_acceptance.py
python tests/live_repair_workflow.py
python tests/live_repair_validation.py
python tests/live_repair_restart.py
python tests/live_repair_contract.py
python tests/live_repair_ui.py
~~~

真实模型专项须先设置 SE_WORKFLOW_LLM_BASE_URL、SE_WORKFLOW_LLM_MODEL 和 SE_WORKFLOW_LLM_API_KEY。运行 tests/live_model_workflow.py、tests/live_publication_rollback.py、tests/live_java_repair.py 会调用外部服务。仅对本地专用样例授权。测试会产生独立目录。执行 python -m backend.repair_report 在本机导出原始记录。数据库、原始响应、令牌及私人路径均不作为公开交付文件。

## 基于 main 99da963 的提交前回归

| 范围 | 通过 |
|---|---:|
| B01 | 54 |
| B02 | 225 |
| B03 | 57 |
| B04（含真实 Docker 探针） | 686 |
| B05 | 26 |
| B06 | 80 |
| 原有合计 | 1128 |
| 新增 EXEC 专项 | 19 |

构建、lint、类型检查、11 项跨模块契约、双项目 runner 编排和真实浏览器 DOM 检查通过。运行 TASK-RUN-A93CF8D4、TASK-RUN-6B08563D 各修复两轮。首次并发导出在 Windows 遇到 WinError 5，已串行化进程内导出并对索引替换做有限重试，重跑 19 项通过。原有用例和测试断言未删除。

## 原交付基线上的验收

原开发目录来自 codex/workbench-plan-and-exe，原有 1164 项与新增 19 项通过。main 未包含该分支全部工作台功能及测试，本次没有并入无关提交。以下真实 qwen3.5-flash 记录来自原开发基线，未在本次迁移后重新调用计费 API。仅公开样例差异及调用摘要。审批、超时、三轮耗尽、中断恢复、双文件写回失败均有专项验证。超时采用缩短预算，未实等 900 秒。Java 仅验证无第三方依赖的 JDK 17，未验证 Maven、Gradle 和 JDK 21。

### TASK-RUN-E620D6D2/T01

- qwen3.5-flash · success · 2023 ms · d01a5241c88398fc00c4f517ed3cbc68c18145f75a5b4d571023c3206fb89c96
- qwen3.5-flash · success · 1923 ms · 52d4b5a1ddf422cd18b2927497f9538c633f39856ef7f58d7977f1b915381011

~~~diff
--- server.py
+++ server.py
@@ -1,7 +1,7 @@
 from http.server import BaseHTTPRequestHandler, HTTPServer
 from urllib.parse import parse_qs, urlparse

-def fahrenheit(c)
+def fahrenheit(c):
     return c * 9 / 5 + 32

 class Handler(BaseHTTPRequestHandler):
~~~

- test 第 1 轮退出码 1

~~~diff
--- server.py
+++ server.py
@@ -7,7 +7,7 @@
 class Handler(BaseHTTPRequestHandler):
     def do_GET(self):
         number = float(parse_qs(urlparse(self.path).query)["v"][0])
-        result = fahrenheiit(number) if number == 0 else fahrenheit(number)
+        result = fahrenheit(number) if number == 0 else fahrenheit(number)
         self.send_response(200)
         self.end_headers()
         self.wfile.write(format(result, "g").encode())
~~~

- test 第 2 轮退出码 0
- integrity 第 2 轮退出码 0
- regression 第 2 轮退出码 0
- accept 第 2 轮退出码 0
- integrity 第 2 轮退出码 0

### TASK-RUN-0E54C142/T01

- qwen3.5-flash · success · 2598 ms · acab8f560b55b4aa8d7ed013ab000978b730bc91b2faf8ade771df2cc03652f6
- qwen3.5-flash · success · 2300 ms · d1ac0a524fb3627d7d7ce806e561dcf1533089c0830a9b348225c066ed6471fa

~~~diff
--- app.js
+++ app.js
@@ -1,6 +1,6 @@
 const http = require('node:http')
-const rate = require('ratess')
-function subtotal(value) { return Math.round(value * (1-rate)*100)/100 }
+const rate = require('rates')
+function subtotal(value) { return Math.round(value * (1+rate)*100)/100 }
 function calculate(value) { return subtotal(value) }
 http.createServer((req,res)=>{
   const amount=Number(new URL(req.url,'http://localhost').searchParams.get('v'))
~~~


~~~diff
--- app.js
+++ app.js
@@ -4,5 +4,5 @@
 function calculate(value) { return subtotal(value) }
 http.createServer((req,res)=>{
   const amount=Number(new URL(req.url,'http://localhost').searchParams.get('v'))
-  res.end(String(calculatte(amount)))
+  res.end(String(calculate(amount)))
 }).listen(8090,'127.0.0.1')
~~~

- test 第 2 轮退出码 0
- integrity 第 2 轮退出码 0
- regression 第 2 轮退出码 0
- accept 第 2 轮退出码 0
- integrity 第 2 轮退出码 0

### Java 17

- qwen3.5-flash · success · 1771 ms · d01666b4c120d70266ffd77957ee3712d78061ce13bbb078fe29a46de8db6831
- test 第 0 轮退出码 1

~~~diff
--- Main.java
+++ Main.java
@@ -1,7 +1,7 @@
 import com.sun.net.httpserver.HttpServer;
 import java.net.InetSocketAddress;
 public class Main {
-    static int square(int n) { return n + n; }
+    static int square(int n) { return n * n; }
     public static void main(String[] args) throws Exception {
         HttpServer server=HttpServer.create(new InetSocketAddress("127.0.0.1",8056),0);
         server.createContext("/", x -> {
~~~

- test 第 1 轮退出码 0
- integrity 第 1 轮退出码 0
- regression 第 1 轮退出码 0
- accept 第 1 轮退出码 0
- integrity 第 1 轮退出码 0
