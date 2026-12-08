# 论文网站和远程 Qwen

## 打开网页

在「方向检索 → 找创新点」点击「选择论文」可回到当前范围的主题地图。逐层点击词云，在论文清单中勾选后返回「找创新点」。主题树每一层、方向检索结果以及桑基图中的清单都可以选择。本范围全选包含所有分页。切换刊会、方向或页面会保留勾选。

在「找创新点」填写兼容 OpenAI Chat Completions 的 HTTPS API 地址、个人 Key 和模型 ID。「测试连接」成功后即可开始。浏览器把勾选名单按批次交给 Qwen。摘要读取器按 DOI、arXiv 编号，或严格匹配的题名和年份核对公共学术记录；每张阅读卡附上原句和出处。跳过的论文和原因也会留在报告中。所有摘要均缺失时可补充来源和摘要。会议日程、DataCite、OpenAIRE 以及按已查明 DOI 查询的登记记录也可作为摘要出处。

点击「停止」会中断当前网页请求并保存进度，点击「从上一步继续」可续跑。「退出本次研究」将已完成的材料收进「历史使用记录」。在同一浏览器中展开即可查看卡片、梗概、详文和已完成的下载报告。成功生成三条创新点后只取消本次名单的勾选。

「研究记录」对照表列出本次三份报告。每份报告从 1 开始编号，同一小项的挑战、具体做法和与所选论文的区别排在一起。点击挑战前的编号可跳到该项详文。报告还包括实现路线、对照实验、指标和证伪条件。三条写完后可下载一个完整 Markdown 报告。研究进度和结果存于当前浏览器的 IndexedDB。关页后重开同一浏览器，重新输入 Key 后可从已完成步骤继续。Key 仅驻留在当前页面内存，直接发往所填模型地址。

## 让模型服务接受网页请求

Hugging Face 负责提供静态网页。用户的浏览器直接访问模型服务。公开 Space 的来源为 `https://lynchjames0315-paper-atlas.static.hf.space`。自部署时用开发者工具查看实际页面的 Origin。模型主机必须能由使用者的网络访问，域名证书要有效。

1. 在模型主机或它已有的反向代理上，为 `/v1/models`、`/v1/chat/completions` 开启 CORS。允许上述来源、`GET` 和 `POST`，允许请求头 `Authorization, Content-Type`。浏览器首先发出的 `OPTIONS` 不带 Key，服务应返回 204 或 200。实际请求及错误响应也应包含 `Access-Control-Allow-Origin`。模型服务继续核验实际请求的 Key。
2. 如果现有网关使用 Python 标准库的 HTTP handler，可将本项目的 `atlas_cors.py` 放在网关程序旁，通过 `from atlas_cors import AtlasCorsMixin` 导入，再将原类的定义改为 `class Handler(AtlasCorsMixin, BaseHTTPRequestHandler):`。若原类自定义了 `end_headers`，应通过 `super().end_headers()` 调用父类。如果使用其他框架，按第一步配置其 CORS 中间件。重载的是模型网关进程。[可复用的网关配置](../research-gateway/atlas_cors.py)
3. 在能够代表用户网络的电脑测试预检。将 `QWEN_BASE` 设为实际 API 地址（以 `/v1` 结尾）。

   ```bash
   curl -i -X OPTIONS "$QWEN_BASE/chat/completions" \
     -H 'Origin: https://lynchjames0315-paper-atlas.static.hf.space' \
     -H 'Access-Control-Request-Method: POST' \
     -H 'Access-Control-Request-Headers: authorization,content-type'
   ```

4. 打开公开网页，在「找创新点」输入个人 Key，点「测试连接」。勾选两篇能在来源中核实摘要的论文，从头运行一次，并在切换页面和重新打开后核对卡片及最终下载。错误码 401 表示需要核对 Key，预检 501 表示网关尚未处理浏览器的 OPTIONS 方法。

## 发布和更新题录

`paper-atlas demo` 生成小型样例，`paper-atlas fetch --output <新目录>` 固定公开 Space 的版本并重建静态网页，`paper-atlas serve --output <目录>` 在本机浏览。更新原生目录时，以出版方登记题录、官方学术数据库和会议清单对照，再校验 DOI 去重、各年卷的研究条目与主题树篇数。题录保留出处和已知的合法获取链接，全文由读者在来源页面访问。[更新程序](../paper_trends/atlas_online_update.py)
