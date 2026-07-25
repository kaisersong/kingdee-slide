# 多媒体处理与离线播放

## 处理决策

媒体路径只用于生成，不能原样写入 HTML。生成器按以下固定规则处理，不提供阈值配置：

| 媒体 | 处理方式 |
|---|---|
| 内置品牌图片 | 继续由品牌资产清单内联 |
| PNG、JPEG、WebP、GIF、安全 SVG，原始或解码后 `<= 512 KiB` | 内联为 `data:image/*;base64,...` |
| 受支持图片 `> 512 KiB` | 写入 `<deck>.assets` |
| MP4、WebM | 无论大小都写入 `<deck>.assets` |
| 视频海报 | 按图片的 `512 KiB` 规则处理 |
| UTF-8 WebVTT 字幕 | 至少包含一个 cue，内联为 `data:text/vtt;base64,...`，最大 1 MiB |

字幕不能作为相对 `.vtt` 放入 sidecar：Chromium 在直接打开 `file://` HTML 时会把文件 URL 视为不同安全源并拒绝文本轨。字幕内联后仍可离线解析和显示。

生成器不下载远程媒体、不调用 `ffmpeg`、不转码。视频仅检查容器签名，真实编码兼容性由 Browser QA 判定。MP4 推荐 H.264/AAC，WebM 推荐 VP8/VP9/Opus。

## 推荐素材目录

输入文件的相对路径以 YAML 或 JSON 所在目录为基准。建议把可编辑源文件整理为：

```text
report-source/
  report.yaml
  media/
    images/
      architecture.png
    videos/
      product-demo.mp4
    posters/
      product-demo.jpg
    captions/
      product-demo.zh-CN.vtt
```

图片输入：

```yaml
- kind: image
  data:
    file: ./media/images/architecture.png
    alt: AI 原生 ERP 能力架构
    caption: 共享能力与场景包关系
```

`standard` 场景的视频输入：

```yaml
- kind: video
  data:
    file: ./media/videos/product-demo.mp4
    poster_file: ./media/posters/product-demo.jpg
    captions_file: ./media/captions/product-demo.zh-CN.vtt
    alt: 产品演示视频
    caption: 智能审批端到端演示
```

`file`、`poster_file`、`captions_file` 都是生成阶段字段。最终 IR 和 HTML 不保留绝对源路径。只接受普通本地文件；HTTP(S)、`file://`、目录、设备文件、符号链接、路径穿越和位于目标 `<deck>.assets` 内的源文件均拒绝。兼容已有 Base64 图片输入，但解码后最大 64 MiB；更大的图片必须改用 `file`，避免结构化输入造成内存尖峰。

## 交付目录

当所有用户图片都不超过 `512 KiB` 且没有视频时，只生成 HTML。存在大图片、外置海报或视频时，输出固定为：

```text
delivery/
  经营汇报.html
  经营汇报.assets/
    b-4f3a6c9d20e1/
      media-manifest.json
      images/
        <完整 SHA-256>.png
      videos/
        <完整 SHA-256>.mp4
      posters/
        <完整 SHA-256>.jpg
```

- `<deck>.assets` 必须与 HTML 同级；bundle 名固定为 `b-<12 hex>`。
- 资源文件名使用完整 SHA-256，清单记录角色、MIME、字节数、摘要和原始 basename。
- HTML 只写规范 URL 编码的相对路径，不写用户机器上的绝对路径。
- HTML 引用、`media-manifest.json` 和 bundle 实际文件必须精确一致；缺失、篡改、额外文件或符号链接都会验证失败。
- 复制、压缩或发送时，把 HTML 和整个同名 `.assets/` 目录作为一个整体；不要只发送 HTML。
- 可以移动包含二者的上层目录，但不要单独改 HTML 或 `.assets` 的名称。需要改名时用新的 `--output` 重新生成。

用户可直接双击 HTML 以 `file://` 播放。sidecar 模式下页面的单 HTML Save 被禁用，因为它无法携带视频和大图；修改后应回到结构化源文件重新生成。无 sidecar 的单文件输出保留 Save。

## 验证与交付

```bash
python3 scripts/generate.py --scenario standard --input report-source/report.yaml --output delivery/经营汇报.html
python3 scripts/browser_qa.py delivery/经营汇报.html --report delivery/经营汇报.browser.json --work-dir delivery/经营汇报-screenshots
```

生产命令不接受 `--report`；正式 generate/browser/final 报告位于已安装的 content-addressed evidence 中。Browser QA 必须逐页确认图片 `complete && naturalWidth > 0`、视频 `readyState >= HAVE_METADATA` 且具有有效时长和画面尺寸、没有 `MediaError`、海报可加载、字幕 track 为 `LOADED` 且至少解析出一个 cue。Browser QA 报告中的 `evidence.media.final_verified` 也必须为 true。交付前还要把 HTML 和 `.assets` 复制到一个新目录，在保持文件名和同级结构的前提下再次从 `file://` 验证。
