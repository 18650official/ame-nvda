// AleAI 文档窗口的页面脚本。
//
// 只做三件事：向本地服务要当前文件的内容、渲染成 HTML、发现文件变了就重画。
// 渲染全部在浏览器里做（markdown-it + KaTeX + highlight.js），所以窗口本身
// 不依赖 NVDA，也不依赖任何外网资源。

(function () {
  'use strict';

  var docEl = document.getElementById('doc');
  var titleEl = document.getElementById('title');
  var statusEl = document.getElementById('status');
  var histBtn = document.getElementById('histBtn');
  var panel = document.getElementById('panel');
  var histList = document.getElementById('histList');

  var state = { rev: 0, file: '', text: '', rendered: false, first: true };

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

  function setStatus(text, kind) {
    statusEl.textContent = text;
    statusEl.className = kind || '';
  }

  function renderDocument(text) {
    var anchor = scrollAnchor();
    var html = sanitize(parser.render(text || ''));
    docEl.innerHTML = html;
    renderMath(docEl);
    highlightAll(docEl);
    restoreScroll(anchor);
    state.rendered = true;
  }

  function updateHeader(data) {
    if (data.name) {
      titleEl.textContent = data.name;
      titleEl.title = data.file || '';
      document.title = 'AleAI 文档 — ' + data.name;
    } else {
      titleEl.textContent = '还没有打开文件';
    }
    var stamp = data.updated ? ' · 更新于 ' + data.updated : '';
    setStatus('实时渲染' + stamp, 'live');
  }

  function poll() {
    var headers = {};
    if (state.rev) headers['If-None-Match'] = '"' + state.rev + '"';
    fetch('/api/doc', { headers: headers, cache: 'no-store' }).then(function (response) {
      if (response.status === 304) {
        setStatus('实时渲染 · 没有新改动', 'live');
        return null;
      }
      return response.json();
    }).then(function (data) {
      if (!data || !data.ok) return;
      var changed = data.rev !== state.rev || data.file !== state.file;
      state.rev = data.rev;
      state.file = data.file || '';
      updateHeader(data);
      if (data.missing) {
        docEl.innerHTML = '<div id="empty">文件已不在原来的位置：' + escapeHtml(data.file || '') + '</div>';
        return;
      }
      if (changed || !state.rendered) {
        var anchor = scrollAnchor();
        renderDocument(data.markdown);
        if (state.first) {
          state.first = false;
          (document.scrollingElement || document.documentElement).scrollTop = 0;
        } else {
          restoreScroll(anchor);
        }
        if (panel.hidden === false) loadHistory();
      }
    }).catch(function () {
      setStatus('渲染服务没有响应，正在重试…', 'error');
    });
  }

  function escapeHtml(text) {
    return String(text).replace(/[&<>"']/g, function (ch) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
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
        histList.innerHTML = '<li class="sub">还没有历史记录。</li>';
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

  histBtn.addEventListener('click', function () { togglePanel(); });

  document.addEventListener('keydown', function (event) {
    if (event.ctrlKey || event.altKey || event.metaKey) return;
    if (event.key === 'h' || event.key === 'H') {
      var tag = (event.target && event.target.tagName) || '';
      if (tag === 'INPUT' || tag === 'TEXTAREA') return;
      togglePanel();
      event.preventDefault();
    }
    if (event.key === 'Escape' && !panel.hidden) {
      togglePanel(false);
      event.preventDefault();
    }
  });

  poll();
  window.setInterval(poll, 500);
})();
