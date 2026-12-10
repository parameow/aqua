// Skein's Markdown renderer and code highlighter. No dependencies: everything is
// escaped first, so model output can never inject HTML into the page.
(() => {
  "use strict";
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const WRAP_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M4 12h13a3 3 0 0 1 0 6h-4M4 18h5"/><path d="m15 16-2 2 2 2"/></svg>';
  const COPY_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="8" y="8" width="12" height="12" rx="2.5"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/></svg>';

  // ---------------- syntax highlighting ----------------
  const words = (s) => new Set(s.split(" "));
  const C_LIKE = "if else for while do switch case default break continue return goto try catch finally throw new delete class struct enum union interface extends implements public private protected static const final virtual override abstract void int long short char float double bool boolean byte unsigned signed auto var let fn func function package import using namespace include define typedef sizeof this self super null nil true false NULL nullptr mut pub impl trait where match loop as in use mod crate async await yield go defer chan map range select type string";
  const LANGS = {
    js: { kw: words("break case catch class const continue debugger default delete do else export extends finally for from function if import in instanceof let new of return super switch this throw try typeof var void while with yield async await static get set null undefined true false NaN Infinity"), line: "//", block: true, tpl: true },
    py: { kw: words("and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield None True False self cls match case print len range"), hash: true, triple: true },
    sh: { kw: words("if then else elif fi for while until do done case esac in function return export local readonly echo printf cd exit set unset source sudo alias declare eval exec shift test true false"), hash: true, vars: true, dash: true },
    ps: { kw: words("function param if else elseif foreach for while do until switch return try catch finally throw begin process end break continue exit filter in"), hash: true, vars: true, ci: true, dash: true },
    sql: { kw: words("select from where and or not insert into values update set delete create table drop alter add column join left right inner outer full cross on group by order having limit offset as null is in like between distinct union all primary key foreign references index view default case when then else end exists count sum avg min max with returning"), line: "--", block: true, ci: true },
    c: { kw: words(C_LIKE), line: "//", block: true, hashDirective: true },
    css: { kw: words("important inherit initial unset none auto"), block: true, css: true, dash: true },
    yaml: { kw: words("true false null yes no on off"), hash: true, keys: true, dash: true },
    json: { kw: words("true false null"), keys: true },
    rb: { kw: words("def end if elsif else unless while until for in do return class module self nil true false and or not begin rescue ensure raise yield require puts attr_accessor"), hash: true },
    html: { markup: true },
  };
  const ALIAS = {
    javascript: "js", jsx: "js", ts: "js", tsx: "js", typescript: "js", mjs: "js", cjs: "js", node: "js",
    python: "py", python3: "py", py3: "py",
    bash: "sh", shell: "sh", zsh: "sh", console: "sh", shellsession: "sh", sh: "sh",
    powershell: "ps", ps1: "ps", pwsh: "ps", bat: "ps", cmd: "ps", batch: "ps",
    sql: "sql", postgres: "sql", mysql: "sql", sqlite: "sql",
    c: "c", h: "c", cpp: "c", "c++": "c", cc: "c", hpp: "c", cs: "c", csharp: "c", java: "c", kotlin: "c", kt: "c", go: "c", golang: "c", rust: "c", rs: "c", swift: "c", scala: "c", dart: "c", php: "c",
    css: "css", scss: "css", less: "css",
    yaml: "yaml", yml: "yaml", toml: "yaml", ini: "yaml", conf: "yaml", dockerfile: "sh", makefile: "sh",
    json: "json", jsonc: "json", json5: "json",
    ruby: "rb", rb: "rb",
    html: "html", xml: "html", svg: "html", vue: "html", svelte: "html",
  };
  for (const k of Object.keys(LANGS)) ALIAS[k] = k;
  const span = (cls, text) => `<span class="hl-${cls}">${esc(text)}</span>`;

  function highlightMarkup(code) {
    return code.replace(/(<!--[\s\S]*?-->)|(<\/?)([\w:-]+)((?:\s+[\w:@.-]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?)*)(\s*\/?>)|([^<]+|<)/g,
      (m, com, open, tag, attrs, close, text) => {
        if (com) return span("c", com);
        if (text !== undefined) return esc(text);
        const a = attrs.replace(/([\w:@.-]+)(\s*=\s*)?("[^"]*"|'[^']*'|[^\s>]+)?/g, (x, name, eq, val) =>
          span("f", name) + (eq ? esc(eq) : "") + (val ? span("s", val) : ""));
        return esc(open) + span("k", tag) + a + esc(close);
      });
  }

  function highlight(code, lang) {
    const key = ALIAS[String(lang || "").toLowerCase()];
    const L = LANGS[key];
    if (!L) return esc(code);
    if (L.markup) return highlightMarkup(code);
    const parts = [];
    if (L.block) parts.push("\\/\\*[\\s\\S]*?(?:\\*\\/|$)");
    if (L.line) parts.push(L.line.replace(/\//g, "\\/") + "[^\\n]*");
    if (L.hash) parts.push("#[^\\n]*");
    if (L.hashDirective) parts.push("(?<=^|\\n)[ \\t]*#[a-z]+[^\\n]*");
    if (L.triple) parts.push('"""[\\s\\S]*?(?:"""|$)', "'''[\\s\\S]*?(?:'''|$)");
    const comment = parts.join("|");
    const strings = ['"(?:\\\\[\\s\\S]|[^"\\\\\\n])*"?', "'(?:\\\\[\\s\\S]|[^'\\\\\\n])*'?"];
    if (L.tpl) strings.push("`(?:\\\\[\\s\\S]|[^`\\\\])*`?");
    const re = new RegExp(
      `(${comment || "(?!)"})|(${strings.join("|")})|(\\b0[xob][\\da-f_]+\\b|\\b\\d[\\d_]*(?:\\.\\d+)?(?:e[+-]?\\d+)?[a-z]*\\b)|(${L.vars ? "\\$\\{?[\\w:]+\\}?" : "(?!)"})|([A-Za-z_$][\\w$${L.dash ? "-" : ""}]*)|([\\s\\S])`,
      "gi"
    );
    let out = "";
    let m;
    re.lastIndex = 0;
    while ((m = re.exec(code))) {
      const [all, com, str, num, v, word] = m;
      if (com) out += span("c", com);
      else if (str) {
        const after = code.slice(re.lastIndex).match(/^\s*:/);
        out += span(L.keys && after ? "f" : "s", str);
      } else if (num) out += span("n", num);
      else if (v) out += span("f", v);
      else if (word) {
        const w = L.ci ? word.toLowerCase() : word;
        if (L.kw.has(w)) out += span("k", word);
        else if (L.keys && /^\s*:/.test(code.slice(re.lastIndex)) && !L.css) out += span("f", word);
        else if (/^\s*\(/.test(code.slice(re.lastIndex))) out += span("f", word);
        else if (L.css && /^\s*:/.test(code.slice(re.lastIndex))) out += span("f", word);
        else out += esc(word);
      } else out += esc(all);
      if (!all) re.lastIndex++;
    }
    return out;
  }

  // ---------------- diffs ----------------
  function diffKind(line, raw) {
    if (line.startsWith("@@")) return "hunk";
    if (raw && /^(diff --git|index |--- |\+\+\+ |new file|deleted file|similarity|rename )/.test(line)) return "hunk";
    if (line.startsWith("+")) return "add";
    if (line.startsWith("-")) return "del";
    return "ctx";
  }
  // Lines that start with '+', '-', ' ' or '@@' (Skein's own edit diffs, or git output).
  function diffHTML(lines, raw) {
    return `<div class="diff">${lines.map((line) => {
      const kind = diffKind(line, raw);
      const text = kind === "hunk" ? line.replace(/^@@ \.\.\. /, "… ") : line.slice(1);
      return `<div class="${kind}">${esc(text) || " "}</div>`;
    }).join("")}</div>`;
  }
  function diffStat(lines) {
    let a = 0, d = 0;
    for (const l of lines) { if (l.startsWith("+") && !l.startsWith("+++")) a++; else if (l.startsWith("-") && !l.startsWith("---")) d++; }
    return { add: a, del: d, html: `<span class="diff-stat"><span class="a">+${a}</span> <span class="d">−${d}</span></span>` };
  }
  function looksLikeDiff(text) {
    if (!text || !/^(diff --git |--- \S|@@ -\d)/m.test(text)) return false;
    const lines = text.split("\n");
    return lines.filter((l) => /^[+-](?![+-]{2} )/.test(l)).length >= 2;
  }

  // ---------------- inline ----------------
  const LINK_ATTRS = 'target="_blank" rel="noopener noreferrer"';
  function inline(src) {
    const slots = [];
    let s = inl(String(src ?? "").replace(/\u0000/g, ""), slots, false);
    for (let i = 0; i < 4 && s.includes("\u0000"); i++) s = s.replace(/\u0000(\d+)\u0000/g, (_, n) => slots[+n]);
    return s;
  }
  function inl(s, slots, nested) {
    const put = (html) => `\u0000${slots.push(html) - 1}\u0000`;
    if (!nested) {
      s = s.replace(/(`+)([^`]|[^`][\s\S]*?[^`])\1(?!`)/g, (_, t, c) => put(`<code>${esc(/^ .* $/.test(c) ? c.slice(1, -1) : c)}</code>`));
      s = s.replace(/\\([\\`*_{}[\]()#+\-.!|~<>])/g, (_, c) => put(esc(c)));
      s = s.replace(/\[([^\]\n]+)\]\(\s*<?((?:https?:\/\/|mailto:)[^\s)>]+)>?(?:\s+"[^"]*")?\s*\)/g,
        (_, t, u) => put(`<a href="${esc(u)}" ${LINK_ATTRS}>${inl(t, slots, true)}</a>`));
      s = s.replace(/<((?:https?:\/\/|mailto:)[^\s>]+)>|\bhttps?:\/\/[^\s<\u0000]*[^\s<\u0000.,:;"'!?)\]*_]/g, (m, angle) => {
        const u = angle || m;
        return put(`<a href="${esc(u)}" ${LINK_ATTRS}>${esc(u)}</a>`);
      });
    }
    return esc(s)
      .replace(/\*\*(?=\S)([\s\S]*?\S)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^\w])__(?=\S)([\s\S]*?\S)__(?!\w)/g, "$1<strong>$2</strong>")
      .replace(/~~(?=\S)([\s\S]*?\S)~~/g, "<del>$1</del>")
      .replace(/(^|[^*\w])\*(?=[^\s*])([^*\n]*?[^\s*])\*(?![*\w])/g, "$1<em>$2</em>")
      .replace(/(^|[^_\w])_(?=[^\s_])([^_\n]*?[^\s_])_(?![_\w])/g, "$1<em>$2</em>");
  }

  // ---------------- blocks ----------------
  const FENCE = /^ {0,3}(`{3,}|~{3,})\s*([^\s`]*)[^`]*$/;
  const HEADING = /^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
  const HR = /^ {0,3}([-*_])(?:\s*\1){2,}\s*$/;
  const LIST = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
  const QUOTE = /^ {0,3}>\s?(.*)$/;
  const TABLE_SEP = /^\s*\|?\s*:?-{1,}:?\s*(\|\s*:?-{1,}:?\s*)*\|?\s*$/;
  const indentOf = (l) => l.match(/^\s*/)[0].replace(/\t/g, "    ").length;

  function splitRow(line) {
    let s = line.trim();
    if (s.startsWith("|")) s = s.slice(1);
    if (s.endsWith("|") && !s.endsWith("\\|")) s = s.slice(0, -1);
    const cells = [];
    let cur = "", code = false;
    for (let i = 0; i < s.length; i++) {
      const c = s[i];
      if (c === "\\" && s[i + 1] === "|") { cur += "|"; i++; continue; }
      if (c === "`") code = !code;
      if (c === "|" && !code) { cells.push(cur.trim()); cur = ""; continue; }
      cur += c;
    }
    cells.push(cur.trim());
    return cells;
  }

  function isBlockStart(line) {
    return FENCE.test(line) || HEADING.test(line) || HR.test(line) || LIST.test(line) || QUOTE.test(line);
  }

  function codeBlock(code, lang) {
    const label = lang || "text";
    const isDiff = /^(diff|patch)$/i.test(lang);
    const body = isDiff
      ? `<pre><code>${code.split("\n").map((l) => `<span class="dl ${diffKind(l, true)}">${esc(l)}</span>`).join("\n")}</code></pre>`
      : `<pre><code>${highlight(code, lang)}</code></pre>`;
    return `<div class="code"><div class="code-head"><span>${esc(label)}</span><span class="code-tools"><button class="copy" type="button" data-wrap-code title="Wrap long lines in every code block">${WRAP_ICON}<span>Wrap</span></button><button class="copy" type="button" data-copy-code>${COPY_ICON}<span>Copy</span></button></span></div>${body}</div>`;
  }

  function parseList(lines, i) {
    const first = lines[i].match(LIST);
    const base = indentOf(first[1]);
    const ordered = /\d/.test(first[2]);
    const start = ordered ? parseInt(first[2], 10) : 1;
    const items = [];
    let cur = null;
    while (i < lines.length) {
      const line = lines[i];
      const m = line.match(LIST);
      if (m && indentOf(m[1]) <= base + 1) {
        if (/\d/.test(m[2]) !== ordered) break;
        cur = { lines: [m[3]], pad: indentOf(m[1]) + m[2].length + 1 };
        items.push(cur);
        i++;
        continue;
      }
      if (!line.trim()) {
        const next = lines[i + 1];
        if (next === undefined || !next.trim()) break;
        const nm = next.match(LIST);
        if (indentOf(next) > base + 1) { cur.lines.push(""); i++; continue; }
        if (nm && /\d/.test(nm[2]) === ordered) { i++; continue; }
        break;
      }
      if (indentOf(line) > base) {
        const strip = Math.min(indentOf(line), cur.pad);
        cur.lines.push(line.replace(/^\s*/, (ws) => " ".repeat(Math.max(0, ws.replace(/\t/g, "    ").length - strip))));
        i++;
        continue;
      }
      if (!isBlockStart(line) && cur.lines[cur.lines.length - 1].trim()) { cur.lines.push(line); i++; continue; }
      break;
    }
    const lis = items.map((it) => {
      let text = it.lines.join("\n");
      let task = "";
      const t = text.match(/^\[([ xX])\]\s+/);
      if (t) {
        task = `<input type="checkbox" disabled${t[1] !== " " ? " checked" : ""}> `;
        text = text.slice(t[0].length);
      }
      let html = render(text);
      if (!it.lines.includes("")) html = html.replace(/^<p>([\s\S]*?)<\/p>/, "$1");
      return task ? `<li class="task">${task}<span>${html}</span></li>` : `<li>${html}</li>`;
    }).join("");
    const tag = ordered ? "ol" : "ul";
    return { html: `<${tag}${ordered && start !== 1 ? ` start="${start}"` : ""}>${lis}</${tag}>`, i };
  }

  function render(src) {
    const lines = String(src ?? "").replace(/\r\n?/g, "\n").split("\n");
    let out = "", para = [], i = 0;
    const flush = () => {
      if (para.length) { out += `<p>${inline(para.join("\n")).replace(/\n/g, "<br>")}</p>`; para = []; }
    };
    while (i < lines.length) {
      const line = lines[i];
      const fence = line.match(FENCE);
      if (fence) {
        flush();
        const marker = fence[1], indent = indentOf(line), code = [];
        i++;
        while (i < lines.length && !new RegExp(`^ {0,3}${marker[0]}{${marker.length},}\\s*$`).test(lines[i])) {
          code.push(lines[i].replace(new RegExp(`^ {0,${indent}}`), ""));
          i++;
        }
        i++;
        out += codeBlock(code.join("\n"), fence[2]);
        continue;
      }
      if (!line.trim()) { flush(); i++; continue; }
      const h = line.match(HEADING);
      if (h) {
        flush();
        const level = Math.min(5, h[1].length + 1);
        out += `<h${level}>${inline(h[2])}</h${level}>`;
        i++;
        continue;
      }
      if (HR.test(line) && !(para.length && /^ {0,3}-+\s*$/.test(line))) { flush(); out += "<hr>"; i++; continue; }
      if (para.length && /^ {0,3}(=+|-+)\s*$/.test(line)) {
        const level = line.trim()[0] === "=" ? 2 : 3;
        out += `<h${level}>${inline(para.join(" "))}</h${level}>`;
        para = [];
        i++;
        continue;
      }
      if (QUOTE.test(line)) {
        flush();
        const q = [];
        while (i < lines.length && lines[i].trim() && (QUOTE.test(lines[i]) || !isBlockStart(lines[i]))) {
          const m = lines[i].match(QUOTE);
          q.push(m ? m[1] : lines[i]);
          i++;
        }
        out += `<blockquote>${render(q.join("\n"))}</blockquote>`;
        continue;
      }
      if (LIST.test(line) && (!para.length || /^\s*([-*+]|1[.)])\s/.test(line))) {
        flush();
        const r = parseList(lines, i);
        out += r.html;
        i = r.i;
        continue;
      }
      if (line.includes("|") && i + 1 < lines.length && TABLE_SEP.test(lines[i + 1]) && lines[i + 1].includes("-")
          && (lines[i + 1].includes("|") || line.trim().startsWith("|"))) {
        const head = splitRow(line);
        const aligns = splitRow(lines[i + 1]).map((c) => (c.startsWith(":") && c.endsWith(":") ? "center" : c.endsWith(":") ? "right" : ""));
        {
          flush();
          i += 2;
          const rows = [];
          while (i < lines.length && lines[i].trim() && lines[i].includes("|")) rows.push(splitRow(lines[i++]));
          const cell = (tag, c, n) => `<${tag}${aligns[n] ? ` style="text-align:${aligns[n]}"` : ""}>${inline(c)}</${tag}>`;
          out += `<div class="table-wrap"><table><thead><tr>${head.map((c, n) => cell("th", c, n)).join("")}</tr></thead><tbody>${
            rows.map((r) => `<tr>${head.map((_, n) => cell("td", r[n] ?? "", n)).join("")}</tr>`).join("")}</tbody></table></div>`;
          continue;
        }
      }
      para.push(line.replace(/^ {1,3}/, ""));
      i++;
    }
    flush();
    return out;
  }

  window.SkeinMD = { render, inline, highlight, diffHTML, diffStat, looksLikeDiff, esc, COPY_ICON };
})();
