// AleAI 文档窗口的页面脚本。
//
// 只做三件事：向本地服务要当前文件的内容、渲染成 HTML、发现文件变了就重画。
// 渲染全部在浏览器里做（markdown-it + KaTeX + highlight.js），所以窗口本身
// 不依赖 NVDA，也不依赖任何外网资源。
//
// 两个和读屏有关的细节，改动前请先想清楚：
//   1. 状态栏每 500 毫秒都可能被轮询碰到。只在文字真的变了的时候写 DOM，
//      否则 Chromium 会一直发无障碍事件，NVDA 的朗读就会被打断（用户说的“断断续续”）。
//   2. 状态栏对屏幕阅读器是装饰，统一 aria-hidden，避免整页朗读时被念到。
//
// PDF 模式：左边是这一页的原样图片，右边是同一页的可重排文字。
// 翻页只用 Ctrl+上/下 和助手接口——不依赖 PageUp/PageDown，那两个键不是每把键盘都有。

(function () {
  'use strict';

  var docEl = document.getElementById('doc');
  var titleEl = document.getElementById('title');
  var statusEl = document.getElementById('status');
  var histBtn = document.getElementById('histBtn');
  var panel = document.getElementById('panel');
  var histList = document.getElementById('histList');
  var pdfBtn = document.getElementById('pdfBtn');
  var invBtn = document.getElementById('invBtn');
  var pdfPane = document.getElementById('pdfpane');
  var pdfImg = document.getElementById('pdfimg');
  var pdfScroll = document.getElementById('pdfscroll');
  var pdfPageEl = document.getElementById('pdfpage');
  var pdfWait = document.getElementById('pdfwait');
  var liveEl = document.getElementById('live');
  var docWrap = document.getElementById('docwrap');
  var pager = document.getElementById('pager');
  var pagelabel = document.getElementById('pagelabel');
  var prevPageBtn = document.getElementById('prevpage');
  var nextPageBtn = document.getElementById('nextpage');
  var searchBar = document.getElementById('searchbar');
  var searchInput = document.getElementById('searchinput');
  var searchInfo = document.getElementById('searchinfo');
  var searchPrevBtn = document.getElementById('searchprev');
  var searchNextBtn = document.getElementById('searchnext');
  var searchCloseBtn = document.getElementById('searchclose');
  var divider = document.getElementById('divider');
  var narrowBtn = document.getElementById('narrow');
  var wideBtn = document.getElementById('wide');

  var BASE_FONT = 16;
  var MIN_ZOOM = 70;
  var MAX_ZOOM = 200;

  var state = {
    rev: 0,
    file: '',
    text: '',
    rendered: false,
    first: true,
    zoom: 0,
    status: ''
  };

  // PDF 这一侧的状态全部来自宿主 /api/pdfstate，页面自己不留第二份。
  var pdf = {
    on: false,
    page: 0,
    total: 0,
    start: 0,
    end: 0,
    hasPrev: false,
    hasNext: false,
    image: '',
    width: 1400,
    pane: 42,
    status: '',
    shownPage: 0
  };

  // 切页防抖：连按 Ctrl+上下 时只在停手 0.5 秒后真正跳一次，
  // 否则每一跳都要起一次解析，画布会被切得七零八落。
  var goTimer = 0;
  var pendingPage = 0;
  // 重新排版后要把焦点放回“同一页的同一块”，不能让读屏跳到开头。
  var focusMemory = null;
  // 只有用户明确跳页（按钮/快捷键）才把焦点挪过去；内容自己长出来时不抢焦点。
  var pendingFocusPage = 0;

  var parser = window.markdownit({
    html: true,
    linkify: true,
    breaks: true,
    typographer: false
  });

  function sanitize(html) {
    if (!window.DOMPurify) return html;
    return window.DOMPurify.sanitize(html, {
      ADD_ATTR: ['target', 'rel', 'align', 'colspan', 'rowspan', 'start', 'data-page', 'data-current'],
      FORBID_TAGS: ['script', 'style', 'iframe', 'frame', 'object', 'embed', 'link', 'meta', 'form', 'input', 'button'],
      FORBID_ATTR: ['onerror', 'onload', 'onclick', 'onmouseover', 'onfocus', 'srcdoc']
    });
  }

  function highlightAll(root) {
    if (!window.hljs) return;
    var blocks = root.querySelectorAll('pre code');
    for (var i = 0; i < blocks.length; i++) {
      try { window.hljs.highlightElement(blocks[i]); } catch (e) { /* 高亮失败不影响阅读 */ }
    }
  }

  function renderMath(root) {
    if (!window.renderMathInElement) return;
    try {
      window.renderMathInElement(root, {
        delimiters: [
          { left: '$$', right: '$$', display: true },
          { left: '\\[', right: '\\]', display: true },
          { left: '$', right: '$', display: false },
          { left: '\\(', right: '\\)', display: false }
        ],
        ignoredTags: ['script', 'noscript', 'style', 'textarea', 'pre', 'code', 'option'],
        throwOnError: false,
        errorColor: '#ff8a8a'
      });
    } catch (e) { /* 公式有问题就留原文 */ }
  }

  // 文字窗格自己是滚动容器：整个窗口不滚，栏目标题和提示条就不会被顶走。
  function docScroll() {
    return docWrap || document.scrollingElement || document.documentElement;
  }

  function scrollAnchor() {
    var scroller = docScroll();
    var top = scroller.scrollTop;
    var atBottom = top + docScroll().clientHeight >= scroller.scrollHeight - 48;
    return { top: top, atBottom: atBottom };
  }

  function restoreScroll(anchor) {
    var scroller = docScroll();
    if (anchor.atBottom) {
      scroller.scrollTop = scroller.scrollHeight;
    } else {
      scroller.scrollTop = anchor.top;
    }
  }

  // 只在文字变化时写 DOM：这条是“朗读不卡顿”的关键。
  function setStatus(text, kind) {
    if (text === state.status) {
      if (statusEl.className !== (kind || '')) statusEl.className = kind || '';
      return;
    }
    state.status = text;
    statusEl.textContent = text;
    statusEl.className = kind || '';
  }

  // 翻页播报：只在页码真的变了的时候说一句，平时不碰 DOM。
  function announce(text) {
    if (!liveEl || !text) return;
    if (liveEl.textContent === text) return;
    liveEl.textContent = text;
  }

  function applyZoom(percent) {
    var value = Math.round(percent);
    if (value < MIN_ZOOM) value = MIN_ZOOM;
    if (value > MAX_ZOOM) value = MAX_ZOOM;
    if (value === state.zoom) return;
    state.zoom = value;
    document.documentElement.style.fontSize = (BASE_FONT * value / 100) + 'px';
  }

  function nudgeZoom(steps) {
    var next = (state.zoom || 100) + steps * 10;
    applyZoom(next);
    // 把新比例告诉宿主，它会记住并写进 viewer-ui.json。
    fetch('/api/zoom', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ value: next })
    }).catch(function () { /* 宿主暂时不应答也不影响继续看 */ });
  }

  // 公式必须先抽出来再渲染 Markdown。
  // 原因：markdown-it 会把数学里的 * 和 _ 当成斜体/强调，一个公式被切碎成
  // <em> 之后，剩下的 $ 就会跨段配对，整段文字变成“公式样式”的乱码。
  // 做法：先保护围栏代码块与行内代码，再把 $$...$$ / $...$ 换成占位符，
  // 最后还原代码占位符交由 markdown-it 渲染，渲染完再用 KaTeX 换回公式。
  function extractMath(text) {
    var items = [];
    var codes = [];
    var mathToken = function (index) { return 'ALEOMATH' + index + 'Z'; };
    var codeToken = function (index) { return 'ALEOCODE' + index + 'Z'; };
    var work = String(text || '');

    // 1a. 保护围栏代码块（``` 或 ~~~，含直到文末未闭合的围栏）
    var lines = work.split(/\r?\n/);
    var outLines = [];
    var fenceChar = '';
    var fenceLen = 0;
    var fenceBuf = [];
    for (var li = 0; li < lines.length; li++) {
      var line = lines[li];
      if (!fenceChar) {
        var openMatch = /^ {0,3}(`{3,}|~{3,})/.exec(line);
        if (openMatch && (openMatch[1][0] !== '`' || line.slice(openMatch[0].length).indexOf('`') < 0)) {
          fenceChar = openMatch[1][0];
          fenceLen = openMatch[1].length;
          fenceBuf = [line];
          continue;
        }
        outLines.push(line);
      } else {
        fenceBuf.push(line);
        var closeRe = new RegExp('^ {0,3}' + fenceChar + '{' + fenceLen + ',}[ \\t]*$');
        if (closeRe.test(line)) {
          codes.push(fenceBuf.join('\n'));
          outLines.push(codeToken(codes.length - 1));
          fenceChar = '';
          fenceLen = 0;
          fenceBuf = [];
        }
      }
    }
    if (fenceChar) {
      codes.push(fenceBuf.join('\n'));
      outLines.push(codeToken(codes.length - 1));
    }
    work = outLines.join('\n');

    // 1b. 保护成对反引号包住的行内代码（支持多反引号定界）
    var inlineOut = '';
    var ci = 0;
    while (ci < work.length) {
      if (work[ci] === '`') {
        var tickEnd = ci;
        while (tickEnd < work.length && work[tickEnd] === '`') tickEnd++;
        var tickLen = tickEnd - ci;
        var closeIdx = -1;
        var scan = tickEnd;
        while (scan < work.length) {
          if (work[scan] === '`') {
            var runEnd = scan;
            while (runEnd < work.length && work[runEnd] === '`') runEnd++;
            if (runEnd - scan === tickLen) {
              closeIdx = runEnd;
              break;
            }
            scan = runEnd;
          } else {
            scan++;
          }
        }
        if (closeIdx > 0) {
          codes.push(work.slice(ci, closeIdx));
          inlineOut += codeToken(codes.length - 1);
          ci = closeIdx;
          continue;
        }
        inlineOut += work.slice(ci, tickEnd);
        ci = tickEnd;
      } else {
        inlineOut += work[ci];
        ci++;
      }
    }
    work = inlineOut;

    var isEscaped = function (str, pos) {
      var bs = 0;
      for (var k = pos - 1; k >= 0 && str[k] === '\\'; k--) bs++;
      return (bs % 2) === 1;
    };

    // 2a. 提取块级公式 $$...$$（跳过奇数个反斜杠转义的 \$$）
    var blockOut = '';
    var bi = 0;
    while (bi < work.length) {
      if (work[bi] === '$' && work[bi + 1] === '$' && !isEscaped(work, bi)) {
        var bEnd = -1;
        var bj = bi + 2;
        while (bj + 1 < work.length) {
          if (work[bj] === '$' && work[bj + 1] === '$' && !isEscaped(work, bj)) {
            bEnd = bj;
            break;
          }
          bj++;
        }
        if (bEnd > bi + 2) {
          items.push({ tex: work.slice(bi + 2, bEnd), display: true });
          blockOut += '\n\n' + mathToken(items.length - 1) + '\n\n';
          bi = bEnd + 2;
          continue;
        }
      }
      blockOut += work[bi];
      bi++;
    }
    work = blockOut;

    // 2b. 提取行内公式 $...$（Pandoc 风格收紧：开 $ 后非空白、闭 $ 前非空白且后非数字、跳过 \$）
    var mathOut = '';
    var mi = 0;
    while (mi < work.length) {
      if (work[mi] === '$' && !isEscaped(work, mi)) {
        // 跳过 $$（未闭合的块级定界符）和 $ 后跟空白的情况
        if (work[mi + 1] === '$' || mi + 1 >= work.length || /\s/.test(work[mi + 1])) {
          mathOut += work[mi];
          mi++;
          continue;
        }
        var closeDollar = -1;
        var j = mi + 1;
        while (j < work.length && work[j] !== '\n') {
          if (work[j] === '\\') {
            j += 2;
            continue;
          }
          if (work[j] === '$') {
            var prevCh = work[j - 1];
            var nextCh = j + 1 < work.length ? work[j + 1] : '';
            if (!/\s/.test(prevCh) && !/[0-9]/.test(nextCh)) {
              closeDollar = j;
              break;
            }
          }
          j++;
        }
        if (closeDollar > mi + 1) {
          var inner = work.slice(mi + 1, closeDollar);
          items.push({ tex: inner, display: false });
          mathOut += mathToken(items.length - 1);
          mi = closeDollar + 1;
          continue;
        }
      }
      mathOut += work[mi];
      mi++;
    }
    work = mathOut;

    // 3. 还原代码占位符（markdown-it 仍看到原始反引号）
    work = work.replace(/ALEOCODE(\d+)Z/g, function (_m, idx) {
      return codes[parseInt(idx, 10)];
    });
    return { text: work, items: items };
  }

  function renderMathItems(root, items) {
    if (!items.length || !window.katex) return;
    var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
    var nodes = [];
    var node;
    while ((node = walker.nextNode())) {
      if (/ALEOMATH\d+Z/.test(node.nodeValue)) nodes.push(node);
    }
    for (var i = 0; i < nodes.length; i++) {
      var current = nodes[i];
      var parts = current.nodeValue.split(/(ALEOMATH\d+Z)/);
      var fragment = document.createDocumentFragment();
      for (var p = 0; p < parts.length; p++) {
        var piece = parts[p];
        var hit = /^ALEOMATH(\d+)Z$/.exec(piece);
        if (!hit) {
          if (piece) fragment.appendChild(document.createTextNode(piece));
          continue;
        }
        var item = items[parseInt(hit[1], 10)];
        if (!item) continue;
        var span = document.createElement('span');
        span.className = item.display ? 'math-display' : 'math-inline';
        try {
          span.innerHTML = window.katex.renderToString(item.tex, {
            displayMode: !!item.display,
            throwOnError: false,
            errorColor: '#ff8a8a',
            strict: false
          });
        } catch (e) {
          span.textContent = item.tex;
        }
        fragment.appendChild(span);
      }
      if (current.parentNode) current.parentNode.replaceChild(fragment, current);
    }
  }

  function renderDocument(text) {
    var anchor = scrollAnchor();
    var split = extractMath(text);
    var html = sanitize(parser.render(split.text || ''));
    docEl.innerHTML = html;
    var heads = docEl.querySelectorAll('h1,h2,h3,h4,h5,h6');
    for (var i = 0; i < heads.length; i++) {
      if (!heads[i].id) heads[i].id = 'h' + i;
    }
    renderMathItems(docEl, split.items);
    highlightAll(docEl);
    restoreScroll(anchor);
    state.rendered = true;
  }

  // 画布往后接页时只把新的那几块追加进去，不重建整篇。
  // 这一条是给浏览模式用的：整篇 innerHTML 重写会让 NVDA 的虚拟缓冲区
  // 一直停在旧内容上，用户以为“页面没变”；追加则是一次文本插入事件。
  function sectionPagesOf(text) {
    var out = [];
    var re = /data-page="(\d+)"/g;
    var match;
    while ((match = re.exec(text || '')) !== null) out.push(parseInt(match[1], 10));
    return out;
  }

  function appendSections(text) {
    var existing = docEl.querySelectorAll('section.pg');
    var known = {};
    for (var i = 0; i < existing.length; i++) {
      known[existing[i].getAttribute('data-page')] = true;
    }
    var pages = sectionPagesOf(text);
    var startIndex = -1;
    for (var p = 0; p < pages.length; p++) {
      if (!known[String(pages[p])]) { startIndex = p; break; }
    }
    if (startIndex < 0) return false;
    // 找到第 startIndex 个 section 在原文里的起点，剩下的整体渲染后追加
    var marker = 'data-page="' + pages[startIndex] + '"';
    var at = text.indexOf(marker);
    if (at < 0) return false;
    var sectionStart = text.lastIndexOf('<section', at);
    if (sectionStart < 0) return false;
    var tail = text.slice(sectionStart);
    var holder = document.createElement('div');
    holder.innerHTML = sanitize(parser.render(tail));
    var nodes = Array.prototype.slice.call(holder.childNodes);
    for (var n = 0; n < nodes.length; n++) {
      docEl.appendChild(nodes[n]);
    }
    renderMath(docEl);
    highlightAll(docEl);
    return true;
  }

  function updateHeader(data) {
    if (data.name) {
      var name = data.name;
      if (titleEl.textContent !== name) {
        titleEl.textContent = name;
        titleEl.title = data.file || '';
      }
      if (document.title !== 'AleAI 文档 — ' + name) document.title = 'AleAI 文档 — ' + name;
    } else if (titleEl.textContent !== '还没有打开文件') {
      titleEl.textContent = '还没有打开文件';
    }
    var zoom = data.zoom || 100;
    if (pdf.on) {
      // 页码只在两处出现：左边原页的标题条（看原页时用）和底部的翻页栏。
      // 顶栏这里再说一遍就是第三次了，删掉。
      setStatus('文字 ' + zoom + '%', 'live');
    } else {      var stamp = data.updated ? ' · 更新于 ' + data.updated : '';
      setStatus('实时渲染 · ' + zoom + '%' + stamp, 'live');
    }
  }

  // ---- PDF 原页 ----

  function applyPdfMode(data) {
    var on = !!data.pdf;
    document.body.classList.toggle('pdf', on);
    pdfBtn.hidden = !on;
    invBtn.hidden = !on;
    divider.hidden = !on;
    if (!on) {
      pdf.on = false;
      pdf.page = 0;
      pdf.total = 0;
      pdf.image = '';
      pdf.shownPage = 0;
      pdf.status = '';
      pdfImg.removeAttribute('src');
      updatePager();
      return;
    }
    pdf.on = true;
    pdf.total = data.total || 0;
    pdf.width = data.width || pdf.width;
    if (pdf.page !== data.page) {
      pdf.page = data.page || 0;
      announce('第 ' + pdf.page + ' 页，共 ' + (pdf.total || '?') + ' 页');
      updatePager();
      if (pendingFocusPage === pdf.page) {
        // 用户按的翻页：等正文渲染完再落焦点（poll 那边会处理）。
      } else {
        // 助手跳页：只换页，不抢焦点。
      }
    }
    pdf.status = data.status || '';
    pdf.start = data.start || pdf.start;
    pdf.end = data.end || pdf.end;
    pdf.hasPrev = !!data.has_prev;
    pdf.hasNext = !!data.has_next;
    // 反色由宿主决定，页面只照着画——插图也是宿主按同一个开关挑的。
    if (typeof data.invert === 'boolean') {
      document.body.classList.toggle('noinvert', !data.invert);
      invBtn.setAttribute('aria-pressed', data.invert ? 'true' : 'false');
    }
    // 原页的“缩放”就是把图片渲染得更宽：1400 像素宽算 100%，铺满窗格。
    var percent = Math.round((pdf.width || 1400) / 1400 * 100);
    pdfImg.style.setProperty('--pdfw', percent + '%');
    applyPane(typeof data.pane === 'number' ? data.pane : pdf.pane);
    pdfPageEl.textContent = pdf.total
      ? '第 ' + pdf.page + ' / ' + pdf.total + ' 页 · 原页 ' + percent + '% · 宽 ' + pdf.pane + '%'
      : '第 ' + (pdf.page || '—') + ' 页';
    pdfImg.alt = 'PDF 第 ' + pdf.page + ' 页原样';
    if (data.image && data.image !== pdf.image) {
      pdf.image = data.image;
      pdfImg.src = data.image;
      pdfWait.hidden = true;
      pdfScroll.scrollTop = 0;
    } else if (!data.image) {
      pdfWait.hidden = false;
      pdfWait.textContent = data.error
        ? '原页打不开：' + data.error
        : (data.status || '等待原页…');
      pdfWait.setAttribute('aria-hidden', 'false');
    }
  }

  // 左窗格宽度：拖动分隔条、按 ‹ ›、Ctrl+Shift+左右都走同一个接口改的是宿主里的值，
  // 页面只是照着画——这样助手在会话里说“PDF 区域宽一点”也是同一个数字。
  function applyPane(percent) {
    var value = Math.round(percent);
    if (!isFinite(value)) return;
    if (value < 20) value = 20;
    if (value > 75) value = 75;
    if (value === pdf.pane) return;
    pdf.pane = value;
    document.documentElement.style.setProperty('--pdfpane', value + '%');
    divider.setAttribute('aria-valuenow', String(value));
    divider.title = '左边占 ' + value + '%（拖动或 Ctrl+Shift+←/→）';
  }

  function setPane(payload) {
    return fetch('/api/pdfpane', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }).then(function (r) { return r.json(); }).then(function (data) {
      if (data && data.ok) applyPdfMode(data);
      return data;
    }).catch(function () { });
  }

  function nudgePane(delta) {
    // 先本地画，再让宿主记住；松手后的轮询会以宿主的值校正。
    applyPane(pdf.pane + delta);
    setPane({ delta: delta });
    announce('左边占 ' + pdf.pane + '%');
  }

  // 一页一屏：换页就把视口退回这一页开头（就一页，不存在“读到中间被打断”）。
  function scrollToCurrentPage() {
    docScroll().scrollTop = 0;
  }

  // 把视口和焦点都移到当前页：只有用户明确翻页时才调用。
  function focusCurrentSection() {
    var section = docEl.querySelector('section.pg[data-current="1"]');
    var target = section || docEl;
    docScroll().scrollTop = Math.max(0, target.getBoundingClientRect().top + docScroll().scrollTop - 8);
    if (section) {
      var first = section.querySelector('p:not(.pgmark), h1, h2, h3, h4, h5, h6, li');
      if (first && first !== document.activeElement) {
        if (!first.hasAttribute('tabindex')) {
          first.setAttribute('tabindex', '-1');
          first.addEventListener('blur', function () { first.removeAttribute('tabindex'); }, { once: true });
        }
        try { first.focus({ preventScroll: true }); } catch (e) { /* 老引擎不支持参数 */ }
      }
    }
    pdf.shownPage = pdf.page;
  }

  function pollPdf() {
    fetch('/api/pdfstate', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (data) {
      if (!data || !data.ok) return;
      if (!data.pdf) {
        if (pdf.on || !divider.hidden || !pager.hidden) applyPdfMode(data);
        return;
      }
      applyPdfMode(data);
      updateHeader({ name: titleEl.textContent, zoom: state.zoom });
    }).catch(function () { /* 宿主暂时不应答 */ });
  }

  function goPdf(payload) {
    return fetch('/api/pdfgo', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }).then(function (r) { return r.json(); }).then(function (data) {
      if (data && data.ok) applyPdfMode(data);
      return data;
    });
  }

  // 连按翻页键时先攒着，停手 500 毫秒再发一次请求。
  function queuePage(target) {
    pendingPage = target;
    if (goTimer) window.clearTimeout(goTimer);
    goTimer = window.setTimeout(function () {
      goTimer = 0;
      if (pendingPage) {
        var wanted = pendingPage;
        pendingPage = 0;
        rememberFocus();
        goPdf({ page: wanted });
      }
    }, 500);
  }

  // 记下当前焦点在哪一页、哪一块，重排之后再找回来。
  function rememberFocus() {
    var el = document.activeElement;
    var section = el && el.closest ? el.closest('section.pg') : null;
    focusMemory = {
      page: section ? parseInt(section.getAttribute('data-page'), 10) : pdf.page,
      text: el ? (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 60) : '',
      tag: el ? el.tagName.toLowerCase() : ''
    };
  }

  function restoreFocus() {
    if (!focusMemory) return false;
    var target = null;
    var section = docEl.querySelector('section.pg[data-page="' + focusMemory.page + '"]');
    if (section) {
      var blocks = section.querySelectorAll('p, h1, h2, h3, h4, h5, h6, li, img, td');
      for (var i = 0; i < blocks.length; i++) {
        var text = (blocks[i].textContent || '').replace(/\s+/g, ' ').trim();
        if (focusMemory.text && text.indexOf(focusMemory.text.slice(0, 24)) === 0) {
          target = blocks[i];
          break;
        }
      }
      if (!target && blocks.length) target = blocks[0];
    }
    if (!target) return false;
    // 段落本身不可聚焦，给它一个临时的 tabindex，读完就撤掉。
    if (!target.hasAttribute('tabindex')) {
      target.setAttribute('tabindex', '-1');
      target.addEventListener('blur', function () { target.removeAttribute('tabindex'); }, { once: true });
    }
    target.focus({ preventScroll: true });
    return true;
  }

  // 画布首尾的按钮已经取消：翻页改由底部实体栏和 Ctrl+上下负责，
  // 页码就是 PDF 页码，前端不再猜“读到哪一页”。
  function currentPageInDom() {
    var here = docEl.querySelector('section.pg[data-current="1"]');
    if (!here) return 0;
    return parseInt(here.getAttribute('data-page'), 10) || 0;
  }

  function updatePager() {
    var on = !!pdf.on;
    pager.hidden = !on;
    if (!on) return;
    var page = currentPageInDom() || pdf.page || 1;
    var total = pdf.total || 0;
    pagelabel.textContent = total ? '第 ' + page + ' 页 / 共 ' + total + ' 页' : '第 ' + page + ' 页';
    prevPageBtn.disabled = page <= 1;
    nextPageBtn.disabled = total > 0 && page >= total;
  }

  function stepPage(delta) {
    var page = currentPageInDom() || pdf.page || 1;
    var total = pdf.total || 0;
    var target = page + delta;
    if (target < 1) return;
    if (total > 0 && target > total) return;
    pendingFocusPage = target;
    queuePage(target);
  }

  function pdfZoom(step) {
    fetch('/api/pdfzoom', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ value: (pdf.width || 1400) + step * 200 })
    }).then(function (r) { return r.json(); }).then(function (data) {
      if (data && data.ok) applyPdfMode(data);
    }).catch(function () { });
  }

  function poll() {
    var headers = {};
    if (state.rev) headers['If-None-Match'] = '"' + state.rev + '"';
    fetch('/api/doc', { headers: headers, cache: 'no-store' }).then(function (response) {
      if (response.status === 304) return null;  // 没变就不碰任何 DOM
      return response.json();
    }).then(function (data) {
      if (!data || !data.ok) return;
      var changed = data.rev !== state.rev || data.file !== state.file;
      var textChanged = data.markdown !== state.text;
      state.rev = data.rev;
      state.file = data.file || '';
      state.text = data.markdown || '';
      updateHeader(data);
      if (data.zoom && data.zoom !== state.zoom) applyZoom(data.zoom);
      if (data.missing) {
        if (docEl.querySelector('#empty') === null) {
          docEl.textContent = '文件已不在原来的位置：' + state.file;
        }
        return;
      }
      if (textChanged || !state.rendered) {
        // 一页一屏：每次换页都整块重画，不做“追加/保留位置”的花样——
        // 页面短，重画没有代价，页码也永远对得上。
        renderDocument(state.text);
        state.pages = sectionPagesOf(state.text);
        updatePager();
        if (state.first) {
          state.first = false;
          docScroll().scrollTop = 0;
        }
        // 焦点：只有用户明确翻页（按钮/Ctrl+上下）才落到页首，其余不动，
        // 免得读到一半被弹回顶上。
        var explicit = pendingFocusPage && pendingFocusPage === currentPageInDom();
        if (explicit) {
          pendingFocusPage = 0;
          focusMemory = null;
          focusCurrentSection();
        } else if (focusMemory) {
          restoreFocus();
          focusMemory = null;
        }
        if (searchBar.hidden === false) runSearch(true);
        if (panel.hidden === false) loadHistory();
      } else if (changed) {
        state.first = false;
      }
    }).catch(function () {
      setStatus('渲染服务没有响应，正在重试…', 'error');
    });
  }

  function loadHistory() {
    fetch('/api/history', { cache: 'no-store' }).then(function (r) { return r.json(); }).then(function (data) {
      if (!data || !data.ok) return;
      histList.innerHTML = '';
      data.history.forEach(function (item) {
        var li = document.createElement('li');
        var button = document.createElement('button');
        button.type = 'button';
        button.className = item.current ? 'current' : '';
        var name = document.createElement('span');
        name.textContent = item.name + (item.exists ? '' : '（已删除）');
        var sub = document.createElement('span');
        sub.className = 'sub';
        sub.textContent = item.path + (item.mtime ? ' · ' + item.mtime : '');
        button.appendChild(name);
        button.appendChild(sub);
        button.addEventListener('click', function () { openFile(item.path); });
        li.appendChild(button);
        histList.appendChild(li);
      });
      if (!data.history.length) {
        var empty = document.createElement('li');
        empty.className = 'sub';
        empty.textContent = '还没有历史记录。';
        histList.appendChild(empty);
      }
    }).catch(function () { /* 面板打不开就算了 */ });
  }

  function openFile(path) {
    fetch('/api/open', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: path })
    }).then(function () {
      if (pdf.on) applyPdfMode({ pdf: false });
      state.rev = 0;
      state.rendered = false;
      state.first = true;
      poll();
      pollPdf();
      loadHistory();
    }).catch(function () { setStatus('打开失败', 'error'); });
  }

  function togglePanel(force) {
    var show = typeof force === 'boolean' ? force : panel.hidden;
    panel.hidden = !show;
    histBtn.setAttribute('aria-expanded', show ? 'true' : 'false');
    if (show) loadHistory();
  }

  function closeWindow() {
    setStatus('正在关闭…', 'live');
    fetch('/api/close', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}'
    }).catch(function () { /* 已经关了 */ });
  }

  // 文档里的链接不能把窗口顶掉：锚点自己滚，外部链接交给系统浏览器。
  function scrollToAnchor(name, label) {
    if (!name) return;
    var el = document.getElementById(name);
    if (!el) {
      var named = document.getElementsByName(name);
      if (named && named.length) el = named[0];
    }
    if (!el && label) {
      // Word 目录的书签名没法还原成元素 id，就按目录文字找同名标题。
      var wanted = String(label).replace(/\s+/g, " ").replace(/[\s.·…]*\d+$/, "").trim().toLowerCase();
      if (wanted) {
        var heads = docEl.querySelectorAll("h1,h2,h3,h4,h5,h6");
        for (var i = 0; i < heads.length; i++) {
          var title = (heads[i].textContent || "").replace(/\s+/g, " ").trim().toLowerCase();
          if (title === wanted || title.indexOf(wanted) === 0) { el = heads[i]; break; }
        }
      }
    }
    if (!el) return;
    var scroller = docScroll();
    scroller.scrollTop = Math.max(0, absoluteTop(el) - 8);
  }

  docEl.addEventListener('click', function (event) {
    var anchor = event.target && event.target.closest ? event.target.closest('a') : null;
    if (!anchor) return;
    var href = anchor.getAttribute('href') || '';
    event.preventDefault();
    event.stopPropagation();
    if (!href) return;
    if (href.charAt(0) === '#') {
      scrollToAnchor(href.slice(1), anchor.textContent);
      return;
    }
    // 没有 # 也当成锚点：Word 目录里常写成 (_Toc123)
    if (href.indexOf('://') < 0 && document.getElementById(href)) {
      scrollToAnchor(href, anchor.textContent);
      return;
    }
    fetch('/api/link', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url: href })
    }).then(function (response) { return response.json(); }).then(function (data) {
      if (data && data.ok === false) setStatus('链接打不开：' + (data.error || ''), 'error');
    }).catch(function () { /* 打不开就算了，别打断阅读 */ });
  });

  histBtn.addEventListener('click', function () { togglePanel(); });

  pdfBtn.addEventListener('click', function () {
    var off = !document.body.classList.contains('nopdf');
    document.body.classList.toggle('nopdf', off);
    pdfBtn.setAttribute('aria-pressed', off ? 'false' : 'true');
    docEl.focus();
  });

  invBtn.addEventListener('click', function () {
    // 反色状态存在宿主里：页面和插图必须用同一套，否则深窗口里会跳出一张白底图。
    fetch('/api/pdfcolor', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ toggle: '1' })
    }).then(function (r) { return r.json(); }).then(function (data) {
      if (data && data.ok) applyPdfMode(data);
    }).catch(function () { });
  });

  // 分隔条：鼠标拖动（拖动时只改样式，松手才告诉宿主）、‹ › 按钮、左右箭头。
  (function wireDivider() {
    var dragging = false;
    function percentFromEvent(event) {
      var width = window.innerWidth || 1;
      var left = Math.min(Math.max(event.clientX, width * 0.2), width * 0.75);
      return Math.round((left / width) * 100);
    }
    divider.addEventListener('pointerdown', function (event) {
      if (event.target === narrowBtn || event.target === wideBtn) return;
      dragging = true;
      divider.setPointerCapture(event.pointerId);
      event.preventDefault();
    });
    divider.addEventListener('pointermove', function (event) {
      if (!dragging) return;
      applyPane(percentFromEvent(event));
    });
    divider.addEventListener('pointerup', function (event) {
      if (!dragging) return;
      dragging = false;
      try { divider.releasePointerCapture(event.pointerId); } catch (e) { /* 已经松了 */ }
      applyPane(percentFromEvent(event));
      setPane({ value: pdf.pane });
      announce('左边占 ' + pdf.pane + '%');
    });
    divider.addEventListener('pointercancel', function () {
      if (!dragging) return;
      dragging = false;
      setPane({ value: pdf.pane });
    });
    divider.addEventListener('keydown', function (event) {
      if (event.key === 'ArrowLeft') {
        nudgePane(-4);
        event.preventDefault();
      } else if (event.key === 'ArrowRight') {
        nudgePane(4);
        event.preventDefault();
      }
    });
    narrowBtn.addEventListener('click', function () { nudgePane(-8); });
    wideBtn.addEventListener('click', function () { nudgePane(8); });
  })();

  // 原页窗格里：上下键滚这一页，Home/End 到页首页尾。
  pdfPane.addEventListener('keydown', function (event) {
    if (event.ctrlKey || event.altKey || event.metaKey) return;
    if (event.key === 'ArrowDown') {
      pdfScroll.scrollTop += 80;
      event.preventDefault();
    } else if (event.key === 'ArrowUp') {
      pdfScroll.scrollTop -= 80;
      event.preventDefault();
    } else if (event.key === 'Home') {
      pdfScroll.scrollTop = 0;
      event.preventDefault();
    } else if (event.key === 'End') {
      pdfScroll.scrollTop = pdfScroll.scrollHeight;
      event.preventDefault();
    }
  });

  document.addEventListener('keydown', function (event) {
    var tag = (event.target && event.target.tagName) || '';
    var typing = tag === 'INPUT' || tag === 'TEXTAREA';

    // Ctrl+F：查找。焦点在查找框里时不重复开。
    if (event.ctrlKey && !event.shiftKey && !event.altKey && !event.metaKey && (event.key === 'f' || event.key === 'F')) {
      if (!typing) {
        openSearch();
        event.preventDefault();
        return;
      }
    }

    // Ctrl+上/下：翻页。和 Ctrl+= 一样，属于“哪种键盘都有的键”。
    // 连按不逐次请求：先攒着，停手 500 毫秒后一次跳到位。
    if (event.ctrlKey && !event.shiftKey && !event.altKey && !event.metaKey && pdf.on) {
      if (event.key === 'ArrowDown') {
        rememberFocus();
        stepPage(1);
        event.preventDefault();
        return;
      }
      if (event.key === 'ArrowUp') {
        rememberFocus();
        stepPage(-1);
        event.preventDefault();
        return;
      }
    }

    // Ctrl+Shift+上/下：只滚文字窗格（焦点在别处也能用）。
    if (event.ctrlKey && event.shiftKey && !event.altKey && !event.metaKey && pdf.on) {
      if (event.key === 'ArrowDown') {
        docScroll().scrollBy(0, docScroll().clientHeight * 0.8);
        event.preventDefault();
        return;
      }
      if (event.key === 'ArrowUp') {
        docScroll().scrollBy(0, -docScroll().clientHeight * 0.8);
        event.preventDefault();
        return;
      }
      // Ctrl+Shift+左右：调左窗格宽度（“原页看不全”时第一步就该按这个）。
      if (event.key === 'ArrowLeft') {
        nudgePane(-6);
        event.preventDefault();
        return;
      }
      if (event.key === 'ArrowRight') {
        nudgePane(6);
        event.preventDefault();
        return;
      }
    }

    if (event.ctrlKey && !event.altKey && !event.metaKey) {
      var key = event.key;
      if (key === 'w' || key === 'W') {
        closeWindow();
        event.preventDefault();
        return;
      }
      // Ctrl+Shift+= / Ctrl+Shift+-：缩放左边那一页原图。
      if (event.shiftKey && (key === '+' || key === '=') && pdf.on) {
        pdfZoom(1);
        event.preventDefault();
        return;
      }
      if (event.shiftKey && (key === '_' || key === '-') && pdf.on) {
        pdfZoom(-1);
        event.preventDefault();
        return;
      }
      if (key === '=' || key === '+') {
        nudgeZoom(1);
        event.preventDefault();
        return;
      }
      if (key === '-' || key === '_') {
        nudgeZoom(-1);
        event.preventDefault();
        return;
      }
      if (key === '0') {
        applyZoom(100);
        fetch('/api/zoom', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ value: 100 })
        }).catch(function () { });
        event.preventDefault();
        return;
      }
    }

    if (typing) return;
    if (event.key === 'h' || event.key === 'H') {
      togglePanel();
      event.preventDefault();
      return;
    }
    if (event.key === 'Escape' && !panel.hidden) {
      togglePanel(false);
      event.preventDefault();
    }
  });

  // ---------------------------------------------------------------------
  // 给助手用的接口：宿主通过 window.aleDocCall(json) 调用，返回 JSON 字符串。
  // 助手拿到的是“现在读到哪、这一页是什么、目录在哪”，不用往窗口里注入按键，
  // 也就不存在焦点跑到别处的问题。
  // ---------------------------------------------------------------------

  function headings() {
    return Array.prototype.slice.call(docEl.querySelectorAll('h1,h2,h3,h4,h5,h6'));
  }

  function headingTitle(el) {
    return (el.textContent || '').replace(/\s+/g, ' ').trim();
  }

  function absoluteTop(el) {
    return el.getBoundingClientRect().top + docScroll().scrollTop;
  }

  // 把一段 DOM 变成可读文本：标题带 #，表格按行，代码块原样，公式给 TeX。
  function plainText(root) {
    var out = [];
    function walk(node) {
      if (node.nodeType === 3) { out.push(node.nodeValue); return; }
      if (node.nodeType !== 1) return;
      var el = node;
      var tag = el.tagName;
      if (el.classList && el.classList.contains('katex')) {
        var ann = el.querySelector('annotation');
        var tex = ann ? ann.textContent : (el.getAttribute('aria-label') || '');
        out.push(' [公式：' + String(tex || '').trim() + '] ');
        return;
      }
      if (tag === 'SCRIPT' || tag === 'STYLE') return;
      if (tag === 'PRE') { out.push('\n```\n' + el.textContent + '\n```\n'); return; }
      if (tag === 'TR') {
        var cells = el.querySelectorAll('th,td');
        var parts = [];
        for (var c = 0; c < cells.length; c++) {
          parts.push(cells[c].textContent.replace(/\s+/g, ' ').trim());
        }
        out.push('\n| ' + parts.join(' | ') + ' |');
        return;
      }
      if (/^H[1-6]$/.test(tag)) {
        out.push('\n\n' + new Array(parseInt(tag.charAt(1), 10) + 1).join('#') + ' ');
      } else if (tag === 'LI') {
        out.push('\n- ');
      } else if (tag === 'P' || tag === 'DIV' || tag === 'BLOCKQUOTE') {
        out.push('\n');
      } else if (tag === 'BR') {
        out.push('\n');
        return;
      }
      for (var i = 0; i < el.childNodes.length; i++) walk(el.childNodes[i]);
    }
    walk(root);
    return out.join('').replace(/\n{3,}/g, '\n\n').trim();
  }

  function scroller() {
    return docScroll();
  }

  function currentHeading() {
    var heads = headings();
    if (!heads.length) return null;
    var el = scroller();
    // 取视口靠上十分之一处作为判定点；整篇开头还在大标题之上时，就算第一个标题。
    var probe = (el.scrollTop || 0) + Math.min(80, docScroll().clientHeight * 0.1);
    var current = null;
    for (var i = 0; i < heads.length; i++) {
      var top = absoluteTop(heads[i]);
      if (top <= probe) current = heads[i];
      else break;
    }
    return current || heads[0];
  }

  function positionInfo() {
    var el = scroller();
    var max = Math.max(1, el.scrollHeight - docScroll().clientHeight);
    var y = el.scrollTop || 0;
    var head = currentHeading();
    var pageHeight = Math.max(1, docScroll().clientHeight);
    var pages = Math.max(1, Math.ceil(el.scrollHeight / pageHeight));
    var percent = Math.round((y / max) * 1000) / 10;
    var page = Math.min(pages, 1 + Math.round((percent / 100) * (pages - 1)));
    var info = {
      ok: true,
      file: state.file,
      zoom: state.zoom,
      percent: percent,
      page: page,
      pages: pages,
      heading: head ? headingTitle(head) : '',
      level: head ? parseInt(head.tagName.charAt(1), 10) : 0,
      heading_id: head ? head.id : '',
      heading_top: head ? Math.round(absoluteTop(head)) : 0,
      headings_count: headings().length,
      scroll_top: Math.round(y),
      scroll_height: el.scrollHeight,
      viewport: docScroll().clientHeight,
      text_length: (state.text || '').length
    };
    if (pdf.on) {
      info.pdf = true;
      info.pdf_page = pdf.page;
      info.pdf_total = pdf.total;
      info.pdf_page_ready = !!pdf.image;
    }
    return info;
  }

  function outline() {
    var heads = headings();
    var el = scroller();
    var max = Math.max(1, el.scrollHeight - docScroll().clientHeight);
    var out = [];
    for (var i = 0; i < heads.length; i++) {
      var top = absoluteTop(heads[i]);
      var section = heads[i].closest ? heads[i].closest('section.pg') : null;
      out.push({
        index: i + 1,
        level: parseInt(heads[i].tagName.charAt(1), 10),
        title: headingTitle(heads[i]),
        percent: Math.round((Math.min(top, max) / max) * 1000) / 10,
        top: Math.round(top),
        pdf_page: section ? parseInt(section.getAttribute('data-page'), 10) : 0
      });
    }
    return out;
  }

  function findHeading(wanted) {
    var needle = String(wanted || '').replace(/\s+/g, ' ').trim().toLowerCase();
    if (!needle) return null;
    var heads = headings();
    var i;
    for (i = 0; i < heads.length; i++) {
      if (headingTitle(heads[i]).toLowerCase() === needle) return heads[i];
    }
    for (i = 0; i < heads.length; i++) {
      if (headingTitle(heads[i]).toLowerCase().indexOf(needle) >= 0) return heads[i];
    }
    return null;
  }

  // 取 [from, to) 这一段里的块级文本。
  function textBetween(from, to) {
    var blocks = docEl.children;
    var chunks = [];
    for (var i = 0; i < blocks.length; i++) {
      var block = blocks[i];
      var top = absoluteTop(block);
      var bottom = top + block.getBoundingClientRect().height;
      if (bottom <= from) continue;
      if (top >= to) break;
      chunks.push(plainText(block));
    }
    return chunks.join('\n\n').trim();
  }

  function sectionText() {
    var head = currentHeading();
    if (!head) return plainText(docEl);
    var from = absoluteTop(head);
    var level = parseInt(head.tagName.charAt(1), 10);
    var to = docEl.scrollHeight + 10000;
    var heads = headings();
    for (var i = 0; i < heads.length; i++) {
      var top = absoluteTop(heads[i]);
      if (top <= from + 1) continue;
      if (parseInt(heads[i].tagName.charAt(1), 10) <= level) { to = top; break; }
    }
    return textBetween(from, to);
  }

  function scrollRequest(req) {
    var el = scroller();
    var to = String(req.to || 'percent').toLowerCase();
    var value = req.value;
    if (to === 'top') {
      el.scrollTop = 0;
    } else if (to === 'bottom') {
      el.scrollTop = el.scrollHeight;
    } else if (to === 'percent') {
      var pct = Math.max(0, Math.min(100, Number(value == null ? 0 : value)));
      el.scrollTop = (el.scrollHeight - docScroll().clientHeight) * pct / 100;
    } else if (to === 'page') {
      var page = Math.max(1, Number(value == null ? 1 : value));
      el.scrollTop = (page - 1) * docScroll().clientHeight;
    } else if (to === 'delta') {
      el.scrollTop = (el.scrollTop || 0) + Number(value || 0) * docScroll().clientHeight;
    } else if (to === 'heading') {
      var target = findHeading(value);
      if (!target) return { ok: false, error: '没有找到标题：' + value };
      el.scrollTop = Math.max(0, absoluteTop(target) - 8);
    } else {
      return { ok: false, error: '不认识的滚动目标：' + to };
    }
    var info = positionInfo();
    info.scrolled_to = to;
    return info;
  }

  function textRequest(req) {
    var scope = String(req.scope || 'page').toLowerCase();
    var body;
    if (scope === 'all' || scope === 'document') {
      body = plainText(docEl);
    } else if (scope === 'section' || scope === 'current_section') {
      body = sectionText();
    } else {
      var el = scroller();
      var top = el.scrollTop || 0;
      body = textBetween(top, top + docScroll().clientHeight);
    }
    var info = positionInfo();
    info.scope = scope;
    info.text = body;
    info.length = body.length;
    info.truncated = body.length > 20000;
    if (info.truncated) info.text = body.slice(0, 20000);
    return info;
  }

  // PDF 专用：翻页也走同一个入口，助手不用记两套接口。
  function pdfRequest(req) {
    var action = String(req.action || 'state').toLowerCase();
    if (action === 'state') {
      return {
        ok: true,
        pdf: pdf.on,
        page: pdf.page,
        total: pdf.total,
        width: pdf.width,
        image: pdf.image,
        status: pdf.status,
        position: positionInfo()
      };
    }
    var payload = {};
    if (req.page != null) payload.page = Number(req.page);
    if (req.delta != null) payload.delta = Number(req.delta);
    if (req.heading) payload.heading = String(req.heading);
    fetch('/api/pdfgo', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }).then(function (r) { return r.json(); }).then(function (data) {
      if (data && data.ok) applyPdfMode(data);
    }).catch(function () { });
    return { ok: true, queued: true, page: pdf.page + (payload.delta || 0) };
  }

  // 在已经渲染出来的文字里找关键词：返回命中的块、页码和一小段上下文。
  // 这是给助手的“文章内容定位”，和渲染器那边的 AI 无关，纯本地。
  function findRequest(req) {
    var needle = String(req.query || req.text || '').trim();
    if (!needle) return { ok: false, error: '要找什么？给 query' };
    var lowered = needle.toLowerCase();
    var limit = Math.max(1, Math.min(60, Number(req.limit || 20)));
    var hits = [];
    var blocks = docEl.querySelectorAll('section.pg, p, li, h1, h2, h3, h4, h5, h6, td');
    for (var i = 0; i < blocks.length && hits.length < limit; i++) {
      var el = blocks[i];
      var text = (el.textContent || '').replace(/\s+/g, ' ').trim();
      if (!text) continue;
      var at = text.toLowerCase().indexOf(lowered);
      if (at < 0) continue;
      var section = el.closest ? el.closest('section.pg') : null;
      var pageNo = section ? parseInt(section.getAttribute('data-page'), 10) : 0;
      var start = Math.max(0, at - 24);
      hits.push({
        page: pageNo || 0,
        top: Math.round(absoluteTop(el)),
        tag: el.tagName.toLowerCase(),
        snippet: (start > 0 ? '…' : '') + text.slice(start, at + needle.length + 36) + '…'
      });
    }
    return {
      ok: true,
      query: needle,
      count: hits.length,
      pages: hits.map(function (hit) { return hit.page; }).filter(function (value, index, all) {
        return value && all.indexOf(value) === index;
      }),
      hits: hits
    };
  }

  window.aleDocCall = function (payload) {
    try {
      var req = typeof payload === 'string' ? JSON.parse(payload) : (payload || {});
      var action = String(req.action || 'position').toLowerCase();
      var result;
      if (action === 'position' || action === 'state') result = positionInfo();
      else if (action === 'outline') result = { ok: true, outline: outline() };
      else if (action === 'text') result = textRequest(req);
      else if (action === 'scroll') result = scrollRequest(req);
      else if (action === 'headings') result = { ok: true, headings: outline() };
      else if (action === 'find') result = findRequest(req);
      else if (action === 'pdf') result = pdfRequest(req);
      else result = { ok: false, error: '不认识的 action：' + action };
      return JSON.stringify(result);
    } catch (e) {
      return JSON.stringify({ ok: false, error: String((e && e.message) || e) });
    }
  };

  // ---------------------------------------------------------------- 查找
  //
  // Ctrl+F 在本页文字里找，命中处用 <mark> 标出来，Enter/Shift+Enter 上下跳；
  // 本页没有就去问宿主“已缓存的页里有没有”（宿主查解析进程，不重新识别）。

  var hits = [];
  var hitIndex = -1;

  function clearHighlights() {
    var marks = docEl.querySelectorAll('mark.hit');
    for (var i = 0; i < marks.length; i++) {
      var mark = marks[i];
      var parent = mark.parentNode;
      if (!parent) continue;
      parent.replaceChild(document.createTextNode(mark.textContent), mark);
      parent.normalize();
    }
    hits = [];
    hitIndex = -1;
  }

  function highlightQuery(query) {
    clearHighlights();
    if (!query) return;
    var lowered = query.toLowerCase();
    var walker = document.createTreeWalker(docEl, NodeFilter.SHOW_TEXT, {
      acceptNode: function (node) {
        if (!node.nodeValue || !node.nodeValue.toLowerCase().indexOf) return NodeFilter.FILTER_REJECT;
        if (node.parentNode && /^(SCRIPT|STYLE|MARK)$/.test(node.parentNode.tagName)) return NodeFilter.FILTER_REJECT;
        if (docEl.ownerDocument.defaultView.getComputedStyle) {
          var style = window.getComputedStyle(node.parentNode);
          if (style && style.visibility === 'hidden') return NodeFilter.FILTER_REJECT;
        }
        return node.nodeValue.toLowerCase().indexOf(lowered) >= 0
          ? NodeFilter.FILTER_ACCEPT
          : NodeFilter.FILTER_REJECT;
      }
    });
    var targets = [];
    var node;
    while ((node = walker.nextNode())) targets.push(node);
    for (var t = 0; t < targets.length; t++) {
      var text = targets[t].nodeValue;
      var lower = text.toLowerCase();
      var at = lower.indexOf(lowered);
      if (at < 0) continue;
      var span = document.createElement('span');
      var last = 0;
      while (at >= 0) {
        if (at > last) span.appendChild(document.createTextNode(text.slice(last, at)));
        var mark = document.createElement('mark');
        mark.className = 'hit';
        mark.textContent = text.slice(at, at + query.length);
        span.appendChild(mark);
        hits.push(mark);
        last = at + query.length;
        at = lower.indexOf(lowered, last);
      }
      if (last < text.length) span.appendChild(document.createTextNode(text.slice(last)));
      targets[t].parentNode.replaceChild(span, targets[t]);
      span.normalize ? span.normalize() : null;
    }
  }

  function showHit(delta) {
    if (!hits.length) return;
    if (hitIndex >= 0 && hits[hitIndex]) hits[hitIndex].classList.remove('current');
    hitIndex = (hitIndex + delta + hits.length) % hits.length;
    var mark = hits[hitIndex];
    mark.classList.add('current');
    var scroller = docScroll();
    var top = mark.getBoundingClientRect().top + scroller.scrollTop;
    scroller.scrollTop = Math.max(0, top - scroller.clientHeight * 0.3);
    searchInfo.textContent = '第 ' + (hitIndex + 1) + ' / ' + hits.length + ' 处';
  }

  function searchElsewhere(query) {
    searchInfo.textContent = '本页没有，正在找已读过的页…';
    fetch('/api/pdfsearch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ q: query, limit: 20 })
    }).then(function (r) { return r.json(); }).then(function (data) {
      var list = (data && data.hits) || [];
      if (!list.length) {
        searchInfo.textContent = '没有找到「' + query + '」（只搜已经读过的页）';
        return;
      }
      var pages = list.map(function (item) { return item.page; });
      searchInfo.textContent = '本页没有；已读过的第 ' + pages.join('、') + ' 页有 ' + list.length + ' 处，按下一个跳过去';
      pendingSearchJump = pages[0];
    }).catch(function () {
      searchInfo.textContent = '搜索服务没有响应';
    });
  }

  var pendingSearchJump = 0;

  function runSearch(keepIndex) {
    var query = String(searchInput.value || '').trim();
    if (!query) {
      clearHighlights();
      searchInfo.textContent = '';
      return;
    }
    if (!keepIndex) hitIndex = -1;
    highlightQuery(query);
    if (hits.length) {
      showHit(keepIndex ? 0 : 1);
    } else if (pendingSearchJump) {
      goPdf({ page: pendingSearchJump });
      pendingSearchJump = 0;
    } else {
      searchElsewhere(query);
    }
  }

  function openSearch() {
    searchBar.hidden = false;
    searchInput.focus();
    searchInput.select();
  }

  function closeSearch() {
    searchBar.hidden = true;
    clearHighlights();
    searchInfo.textContent = '';
    if (docEl.focus) docEl.focus();
  }

  searchInput.addEventListener('input', function () { runSearch(false); });
  searchInput.addEventListener('keydown', function (event) {
    if (event.key === 'Enter') {
      event.preventDefault();
      if (event.shiftKey) { if (hits.length) showHit(-1); else runSearch(false); }
      else { if (hits.length) showHit(1); else runSearch(false); }
    } else if (event.key === 'Escape') {
      event.preventDefault();
      closeSearch();
    }
  });
  searchNextBtn.addEventListener('click', function () { if (hits.length) showHit(1); else runSearch(false); });
  searchPrevBtn.addEventListener('click', function () { if (hits.length) showHit(-1); else runSearch(false); });
  searchCloseBtn.addEventListener('click', closeSearch);

  prevPageBtn.addEventListener('click', function () { stepPage(-1); });
  nextPageBtn.addEventListener('click', function () { stepPage(1); });

  // 字号只有一个来源：宿主的 viewer-ui.json，页面自己不做第二份记忆。
  poll();
  pollPdf();
  window.setInterval(poll, 500);
  window.setInterval(pollPdf, 1200);
})();



