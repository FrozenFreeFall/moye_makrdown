<h1>用 Markdown 写一份图文说明</h1>

你的截图和文稿放在同一个文件夹时，可以这样指定图片宽度。

```html
<img src="LumaCut-Windows.png" width="650" alt="软件界面" />
```

下方示例使用与文稿放在一起的 Markleaf 截图。切换到「源码」查看写法，切换到「阅读」查看排版。

<h2 id="images">图片与图注</h2>

### 固定宽度

将鼠标悬停在图上，查看图片标题。试着把 `width="650"` 改成 `width="420"`。

<img src="代码主题.png" width="650" alt="Markleaf 代码主题设置" title="在「视图」中选择代码主题" />

<h3>按页面宽度居中</h3>

<p align="center">
  <img src="分屏预览.png" width="60%" alt="Markleaf 分屏预览" style="border:2px solid #16786c;border-radius:12px" />
</p>

<h3>按可用宽度选择图片</h3>

<figure>
  <picture>
    <source media="(max-width: 720px)" srcset="启动设置.png" />
    <img src="界面预览.png" width="680" alt="Markleaf 界面示例" />
  </picture>
  <figcaption>窄窗口使用启动设置截图，宽窗口使用完整界面截图。</figcaption>
</figure>

<details>
<summary>如何同时指定宽高，或继续使用 Markdown 图片语法？</summary>

下面将截图放进宽 320 像素、高 160 像素的区域。图像按原比例缩放。

<img src="启动设置.png" width="320" height="160" style="object-fit:contain" alt="启动设置" />

原来的 Markdown 图片也可以直接用。

![表格编辑界面](表格编辑预览.png "width=420")

</details>

<hr />

<h2>正文混排</h2>

在 **Markdown 粗体** 旁边写 <strong>重要说明</strong>、<b>关键词</b>、<em>需要强调的内容</em> 和 <i>Markleaf</i>。

把 <del>旧标题</del> 换成 <u>新标题</u>，再用 <mark>高亮</mark> 标出本次修改。化学式 H<sub>2</sub>O 和面积 16 m<sup>2</sup> 分别用到下标与上标。

<div style="background-color:#edf7f4;color:#21463e;border-left:4px solid #16786c;padding:12px;margin:12px 0;border-radius:8px">
  <span style="color:#a32727;font-size:20px;font-weight:bold">发布前检查</span><br />请为每张截图写上能说明内容的替代文字。
</div>

<font face="Microsoft YaHei" size="4" color="#16786c">旧文稿里的 font 标签也可以设置颜色、字体和字号。</font>

<center>这一行使用 center 居中。</center>

<blockquote>给截图写说明时，先问自己<q>读者看完这张图，下一步该点哪里？</q></blockquote>

<h3>链接、实体与注释</h3>

<a href="#images">返回图片示例</a> · <a href="https://frozenfreefall.github.io/lddev/" title="访问工作室官网">八位一组软件开发工作室</a>

下面的网址会自动识别为链接。

https://spec.commonmark.org/

实体可以写出标签本身，例如 &lt;img&gt;、A&nbsp;&amp;&nbsp;B、3&nbsp;&lt;&nbsp;5。

切到源码模式，可以看到这行下方的 HTML 注释。

<!-- 下次发布时检查截图版本。 -->

<h2>步骤与规格</h2>

<ol>
  <li>按 <kbd>Ctrl</kbd> + <kbd>S</kbd> 保存文稿。</li>
  <li>检查图片和链接。
    <ul>
      <li>图片路径相对于文稿所在的文件夹。</li>
      <li>替代文字写清楚图片内容。</li>
    </ul>
  </li>
  <li>切到阅读模式检查最终效果。</li>
</ol>

<h3>合并表格单元格</h3>

<table width="100%" border="1" cellpadding="6" cellspacing="0">
  <thead>
    <tr><th rowspan="2">图片</th><th colspan="2" align="center">显示设置</th></tr>
    <tr><th>宽度</th><th>对齐</th></tr>
  </thead>
  <tbody>
    <tr><td>代码主题</td><td align="right">650 px</td><td>靠左</td></tr>
    <tr><td>分屏预览</td><td align="right">60%</td><td>居中</td></tr>
  </tbody>
</table>

<h3>术语</h3>

替代文字
: 图片无法显示时，读者仍然可以从 `alt` 了解图片内容。

图注
: 图片旁边的说明文字，可以写在 `figcaption` 中。

<details>
<summary>展开查看更细的标题层级与代码示例</summary>

<h4>四级标题 · 插入图片</h4>

<h5>五级标题 · 设置属性</h5>

<h6>六级标题 · 指定宽度</h6>

行内使用 <code>width="650"</code>。下面的标签放在代码块里，会保留原样。

<pre><code>&lt;img src="代码主题.png" width="650" alt="代码主题" /&gt;</code></pre>

</details>

<h2>音频与视频</h2>

这份示例没有附带音视频。将下方代码中的文件名替换成实际素材路径，复制到代码围栏之外即可使用。

```html
<video controls width="650" title="操作演示">
  <source src="操作演示.mp4" type="video/mp4" />
</video>

<audio controls title="语音说明">
  <source src="语音说明.mp3" type="audio/mpeg" />
</audio>
```
