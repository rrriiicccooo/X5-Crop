# X5 Crop V5 快速启动（开发预览）

本文只适用于仓库 `main` 的未发布 V5 开发源码。当前公开稳定版是 v4.2.8；普通用户请下载 Release 包并
阅读包内随附的对应文档。

## 安装

取得完整仓库源码后，在仓库根目录运行对应安装器：

- macOS：`tools/install/X5_Crop_Mac_install.command`
- Windows：`tools/install/X5_Crop_win_install.bat`

未来 V5 Release 包中的相同安装器位于 `install/`，不带 `tools/` 前缀。安装器寻找 64-bit Python 3.12–3.14，
复用符合版本要求的依赖，并补齐或更新其余依赖。Homebrew 不是前置条件，也不会建立私有虚拟环境。

## 运行一张 source

在仓库根目录运行命令，输入可以是一个 TIFF 或扫描目录，并提供已知 format：

```bash
python3 X5_Crop.py /path/to/scans --format 135
```

省略 `--count` 表示确认匹配片夹的默认完整格数。处理其它已知格数时明确输入：

```bash
python3 X5_Crop.py /path/to/scans --format 120-66 --count 2
```

首次检查先使用新的 Debug 目录，再使用另一个新的目录正式裁切：

```bash
python3 X5_Crop.py /path/to/scans --format 135 --debug-analysis --output /path/to/x5_debug
python3 X5_Crop.py /path/to/scans --format 135 --output /path/to/x5_crops
```

Debug Analysis 只生成诊断 JPG 和报告，不写正式 TIFF。正式运行重新读取原 TIFF，不复用 Debug report。
目标目录必须不存在；若目标已存在，程序保留它并报告输出错误。

## 查看结果

程序从原始扫描直接写出 TIFF，每边以约 3% 留白为目标，优先保护完整画面。
同一条胶片上的照片可以有不同的留边和像素尺寸。边缘清楚时，程序会尽量收窄偏宽的一侧，
包括能确认的多余扫描背景。程序会沿倾斜的分隔多处复查，并用同片其他照片核对画幅。
胶片外缘有起伏或端部只露出一部分时，程序会逐张核对两侧边线，保留最早变色处的过渡区。
片带倾斜时，程序还可以沿前后两道分隔之间的胶片边线，逐张核对哪一侧多留了扫描背景。
片头或片尾多留了扫描背景时，程序会核对照片两端、边线位置和倾角，只收窄确认偏宽的一侧。
两端都能测清的照片可以少留过片间距带来的空余，即使同片其他照片的位置需要推算。
只有一端清楚时，程序也可核对分隔两侧的边缘和同片多张完整照片的宽度，保留最大可能画幅，
从两端等量减少多余留白。
中间照片的位置需要推算时，程序也可用前后两张完整照片和两道清晰分隔核实能收窄多少。
如果原图能确认一侧的照片间隔偏宽，程序可只收窄这一边，保留另一侧的画面范围。
分隔附近有多条边线时，程序会核对两侧的颜色和每条线的归属。倾斜边缘一侧留白偏宽时，
程序还会逐列检查这段片基，保留可能属于画面的区域。
照片紧贴扫描尽头时，程序会保留这一端，只在能确认安全时收窄另一侧的宽边。
片头片尾会保留胶片与扫描背景的过渡区。若能确认照片与片尾标记之间有连续片基，
程序会保留这道片基，减少标记一侧的空余。边缘不清的照片可以多留一些，其他照片仍可单独收窄。

```text
x5_crop_output/
  原文件名_01.tif
  原文件名_02.tif
  needs_review/
  _debug_analysis/
  x5_crop_report.jsonl
  x5_crop_summary.csv
```

程序按 source 整体批准：任一必需 slot 不安全或证据不足，整张 source 都进入 `needs_review`。Deskew 是安全
决定之后的可选整理。完整输入合同、format/count、几何、输出细节和退出码见[中文用户手册](user-guide.zh-CN.md)。
