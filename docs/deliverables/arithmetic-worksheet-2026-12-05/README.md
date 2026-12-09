# 四则混合运算出题器 · 演示版

[ArithmeticWorksheet.exe](ArithmeticWorksheet.exe) 是带独立窗口的 Windows x64 程序。系统需要 .NET Framework 和 Microsoft Edge WebView2 Runtime。程序启动后可离线生成题目、查看答案和核对分步过程。

程序每次生成 10 道题。操作数取 0 到 100，题目含 1 或 2 个运算符。查看答案后，长按「家长核对」并确认即可展开分步过程。重新生成会收起答案和过程。

已在 Windows 上实际启动，验证了出题、答案切换、长按和二次确认。另用独立的有理数运算核对了 400 道固定种子生成的题，检查了约分、符号和结果范围。

## 从源文件重新打包

在 Windows 构建机的仓库根目录执行以下命令。首次打包需要取得固定版本的 WebView2 SDK。

```powershell
$env:PYTHONPATH = 'b04-agent-integration/src'
python -m b04.windows_package 'docs/deliverables/arithmetic-worksheet-2026-12-05/source/index.html' "$env:TEMP/ArithmeticWorksheet.exe"
```

[文件清单](MANIFEST.json)记录已归档文件的 SHA-256。[WebView2 SDK 许可](licenses/WebView2-LICENSE.txt)和[第三方声明](licenses/WebView2-NOTICE.txt)随程序分发。
