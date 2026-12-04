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

(function () {
  'use strict';

  var docEl = document.getElementById('doc');
  var titleEl = document.getElementById('title');
  var statusEl = document.getElementById('status');
  var histBtn = document.getElementById('histBtn');
  var panel = document.getElementById('panel');
  var histList = document.getElementById('histList');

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

  var parser = window.markdownit({
    html: true,
    linkify: true,
    breaks: false,
    typographer: false
  });

  function sanitize(html) {
    if (!window.DOMPurify) return html;
    return window.DOMPurify.sanitize(html, {
      ADD_ATTR: ['target', 'rel', 'align', 'colspan', 'rowspan', 'start'],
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

  function scrollAnchor() {
    var scroller = document.scrollingElement || document.documentElement;
    var top = scroller.scrollTop;
    var atBottom = top + window.innerHeight >= scroller.scrollHeight - 48;
    return { top: top, atBottom: atBottom };
  }

  function restoreScroll(anchor) {
    var scroller = document.scrollingElement || document.documentElement;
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

  function renderDocument(text) {
    var anchor = scrollAnchor();
    var html = sanitize(parser.render(text || ''));
    docEl.innerHTML = html;
    var heads = docEl.querySelectorAll('h1,h2,h3,h4,h5,h6');
    for (var i = 0; i < heads.length; i++) {
      if (!heads[i].id) heads[i].id = 'h' + i;
    }
    renderMath(docEl);
    highlightAll(docEl);
    restoreScroll(anchor);
    state.rendered = true;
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
    var stamp = data.updated ? ' · 更新于 ' + data.updated : '';
    setStatus('实时渲染 · ' + zoom + '%' + stamp, 'live');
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
        var anchor = scrollAnchor();
        renderDocument(state.text);
        if (state.first) {
          state.first = false;
          (document.scrollingElement || document.documentElement).scrollTop = 0;
        } else {
          restoreScroll(anchor);
        }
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
      state.rev = 0;
      state.rendered = false;
      state.first = true;
      poll();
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
    fetch('/api/close', { method: 'POST' }).catch(function () { /* 已经关了 */ });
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
    var scroller = document.scrollingElement || document.documentElement;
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

  document.addEventListener('keydown', function (event) {
    var tag = (event.target && event.target.tagName) || '';
    var typing = tag === 'INPUT' || tag === 'TEXTAREA';

    if (event.ctrlKey && !event.altKey && !event.metaKey) {
      var key = event.key;
      if (key === 'w' || key === 'W') {
        closeWindow();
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
    return el.getBoundingClientRect().top + (window.scrollY || document.documentElement.scrollTop || 0);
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
    return document.scrollingElement || document.documentElement;
  }

  function currentHeading() {
    var heads = headings();
    if (!heads.length) return null;
    var el = scroller();
    // 取视口靠上十分之一处作为判定点；整篇开头还在大标题之上时，就算第一个标题。
    var probe = (el.scrollTop || 0) + Math.min(80, window.innerHeight * 0.1);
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
    var max = Math.max(1, el.scrollHeight - window.innerHeight);
    var y = el.scrollTop || 0;
    var head = currentHeading();
    var pageHeight = Math.max(1, window.innerHeight);
    var pages = Math.max(1, Math.ceil(el.scrollHeight / pageHeight));
    var percent = Math.round((y / max) * 1000) / 10;
    var page = Math.min(pages, 1 + Math.round((percent / 100) * (pages - 1)));
    return {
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
      viewport: window.innerHeight,
      text_length: (state.text || '').length
    };
  }

  function outline() {
    var heads = headings();
    var el = scroller();
    var max = Math.max(1, el.scrollHeight - window.innerHeight);
    var out = [];
    for (var i = 0; i < heads.length; i++) {
      var top = absoluteTop(heads[i]);
      out.push({
        index: i + 1,
        level: parseInt(heads[i].tagName.charAt(1), 10),
        title: headingTitle(heads[i]),
        percent: Math.round((Math.min(top, max) / max) * 1000) / 10,
        top: Math.round(top)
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
      el.scrollTop = (el.scrollHeight - window.innerHeight) * pct / 100;
    } else if (to === 'page') {
      var page = Math.max(1, Number(value == null ? 1 : value));
      el.scrollTop = (page - 1) * window.innerHeight;
    } else if (to === 'delta') {
      el.scrollTop = (el.scrollTop || 0) + Number(value || 0) * window.innerHeight;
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
      body = textBetween(top, top + window.innerHeight);
    }
    var info = positionInfo();
    info.scope = scope;
    info.text = body;
    info.length = body.length;
    info.truncated = body.length > 20000;
    if (info.truncated) info.text = body.slice(0, 20000);
    return info;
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
      else result = { ok: false, error: '不认识的 action：' + action };
      return JSON.stringify(result);
    } catch (e) {
      return JSON.stringify({ ok: false, error: String((e && e.message) || e) });
    }
  };

  // 字号只有一个来源：宿主的 viewer-ui.json，页面自己不做第二份记忆。
  poll();
  window.setInterval(poll, 500);
})();
