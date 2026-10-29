# PDF 中文字体

随应用分发 Noto Sans SC 的 Regular（400）和 SemiBold（600）静态 TrueType 实例，PDF 导出时按需嵌入字形，避免依赖阅读器预装中文字体。

- 上游：[Google Fonts / Noto Sans SC](https://github.com/google/fonts/tree/main/ofl/notosanssc)
- 来源文件：`NotoSansSC[wght].ttf`
- 许可证：SIL Open Font License 1.1，全文见本目录 [OFL.txt](OFL.txt)。
- 转换：使用 fontTools 的 `instantiateVariableFont`，固定 `wght` 为 400 或 600；未裁剪字符集。

字体许可证仅适用于这些字体文件，不表示本项目代码已经选定开源许可证。
