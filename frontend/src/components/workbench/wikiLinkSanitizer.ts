const SKIPPED_TAG_NAMES = new Set([
  "PRE",
  "CODE",
  "A",
  "BUTTON",
  "SCRIPT",
  "STYLE",
  "TEXTAREA",
  "SVG",
]);

const SKIPPED_CLASS_NAMES = [
  "md-editor-katex-inline",
  "md-editor-katex-block",
  "md-editor-mermaid",
  "md-editor-echarts",
  "md-editor-code-head",
];

function shouldSkipElement(el: Element): boolean {
  if (SKIPPED_TAG_NAMES.has(el.tagName.toUpperCase())) {
    return true;
  }
  for (const cls of SKIPPED_CLASS_NAMES) {
    if (el.classList.contains(cls)) {
      return true;
    }
  }
  return false;
}

function hasSkippedAncestor(node: Node, root: Node): boolean {
  let current: Node | null = node.parentNode;
  while (current && current !== root) {
    if (current.nodeType === Node.ELEMENT_NODE && shouldSkipElement(current as Element)) {
      return true;
    }
    current = current.parentNode;
  }
  return false;
}

/**
 * 对 md-editor-v3 渲染后的预览 HTML 执行安全 DOM 解析：
 * 跳过代码块、行内代码、链接、按钮、公式与代码头栏等区域，
 * 将普通文本中的 [[标题]] 转换为 <button type="button" class="pkm-wiki-link" data-wiki-title="...">，
 * 使用 DOM API 构造节点以免疫 XSS 注入。
 */
export function sanitizeWikiLinks(html: string): string {
  if (!html || !html.includes("[[")) {
    return html;
  }

  const doc = new DOMParser().parseFromString(html, "text/html");
  const root = doc.body;
  const walker = doc.createTreeWalker(root, NodeFilter.SHOW_TEXT);

  const textNodes: Text[] = [];
  let currentNode = walker.nextNode();
  while (currentNode) {
    if (
      currentNode.nodeType === Node.TEXT_NODE &&
      currentNode.nodeValue &&
      currentNode.nodeValue.includes("[[") &&
      !hasSkippedAncestor(currentNode, root)
    ) {
      textNodes.push(currentNode as Text);
    }
    currentNode = walker.nextNode();
  }

  const wikiPattern = /\[\[([^\[\]\r\n]+?)\]\]/g;

  for (const textNode of textNodes) {
    const raw = textNode.nodeValue ?? "";
    wikiPattern.lastIndex = 0;

    let lastIndex = 0;
    let match: RegExpExecArray | null;
    let hasReplacement = false;
    const fragment = doc.createDocumentFragment();

    while ((match = wikiPattern.exec(raw)) !== null) {
      const trimmedTitle = (match[1] ?? "").trim();
      if (!trimmedTitle || trimmedTitle.length > 200) {
        continue;
      }

      hasReplacement = true;
      if (match.index > lastIndex) {
        fragment.appendChild(doc.createTextNode(raw.slice(lastIndex, match.index)));
      }

      const button = doc.createElement("button");
      button.type = "button";
      button.className = "pkm-wiki-link";
      button.setAttribute("data-wiki-title", trimmedTitle);
      button.textContent = match[0];
      fragment.appendChild(button);

      lastIndex = match.index + match[0].length;
    }

    if (!hasReplacement) {
      continue;
    }

    if (lastIndex < raw.length) {
      fragment.appendChild(doc.createTextNode(raw.slice(lastIndex)));
    }

    textNode.parentNode?.replaceChild(fragment, textNode);
  }

  return root.innerHTML;
}
