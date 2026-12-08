export const COLORS = ["#43826b", "#527bb2", "#b07736", "#9868a8", "#b35b75", "#388c91"];
export const MAX_NODES = 500;
const MAX_DEPTH = 32;

export function newMap(starter = false) {
  return {
    format: "justtools-mind-map",
    version: 1,
    nodes: [
      { id: "root", parent: null, text: "My big idea", color: COLORS[0], side: "right", collapsed: false },
      ...(starter ? ["Ideas to explore", "Questions to ask", "Next steps"].map((text, index) => ({
        id: `branch-${index}`, parent: "root", text, color: COLORS[index],
        side: index % 2 ? "left" : "right", collapsed: false,
      })) : []),
    ],
  };
}

export function validateMap(value) {
  if (!value || value.format !== "justtools-mind-map" || ![1, 2].includes(value.version) || !Array.isArray(value.nodes)) {
    throw new Error("Choose a JSON mind map saved by this tool (format version 1 or 2).");
  }
  if (!value.nodes.length || value.nodes.length > MAX_NODES) throw new Error(`Maps must contain 1 to ${MAX_NODES} ideas.`);
  const ids = new Set();
  const nodes = value.nodes.map(node => {
    if (!node || typeof node.id !== "string" || !/^[a-zA-Z0-9_-]{1,80}$/.test(node.id) || ids.has(node.id)) {
      throw new Error("The map contains an invalid or duplicate idea ID.");
    }
    ids.add(node.id);
    if (node.parent !== null && typeof node.parent !== "string") throw new Error("Each idea must have a valid parent ID.");
    if (typeof node.text !== "string" || !node.text.trim() || node.text.length > 160 ||
        /[\u0000-\u0008\u000b\u000c\u000e-\u001f]/.test(node.text)) {
      throw new Error("Idea labels must contain 1 to 160 characters, without invalid control characters.");
    }
    if (typeof node.color !== "string" || !/^#[a-fA-F0-9]{6}$/.test(node.color) ||
        !["left", "right"].includes(node.side) || typeof node.collapsed !== "boolean") {
      throw new Error("The map contains invalid colors, branch directions, or collapse settings.");
    }
    if (node.position !== undefined && (!node.position ||
        !Number.isFinite(node.position.x) || !Number.isFinite(node.position.y) ||
        Math.abs(node.position.x) > 100000 || Math.abs(node.position.y) > 100000)) {
      throw new Error("Idea positions must be finite coordinates between -100,000 and 100,000.");
    }
    return {
      id: node.id, parent: node.parent, text: node.text.trim(), color: node.color, side: node.side, collapsed: node.collapsed,
      ...(node.position !== undefined ? { position: { x: node.position.x, y: node.position.y } } : {}),
    };
  });
  const roots = nodes.filter(node => node.parent === null);
  if (!roots.length || (value.version === 1 && roots.length !== 1)) {
    throw new Error("Maps need a central idea. Multiple independent ideas require format version 2.");
  }
  const byId = new Map(nodes.map(node => [node.id, node]));
  for (const node of nodes) {
    const visited = new Set([node.id]);
    let parent = node.parent;
    while (parent !== null) {
      if (!byId.has(parent)) throw new Error("The map refers to a parent that does not exist.");
      if (visited.has(parent)) throw new Error("Branches cannot form a loop.");
      visited.add(parent);
      if (visited.size > MAX_DEPTH + 1) throw new Error(`Maps can have up to ${MAX_DEPTH} levels below the center.`);
      parent = byId.get(parent).parent;
    }
  }
  return { format: "justtools-mind-map", version: value.version, nodes };
}

export const childrenOf = (map, id) => map.nodes.filter(node => node.parent === id);
export const rootOf = map => map.nodes.find(node => node.parent === null);

export function descendants(map, id) {
  const result = new Set();
  const pending = [id];
  while (pending.length) {
    const parent = pending.pop();
    for (const child of childrenOf(map, parent)) {
      result.add(child.id);
      pending.push(child.id);
    }
  }
  return result;
}

export function branchSide(map, id) {
  let node = map.nodes.find(item => item.id === id);
  while (node.parent !== null) {
    const parent = map.nodes.find(item => item.id === node.parent);
    if (parent.parent === null) break;
    node = parent;
  }
  return node.side;
}

export function addIndependentIdea(map, id, position) {
  return validateMap({ ...map, version: 2, nodes: [
    ...map.nodes,
    {
      id, parent: null, text: "New idea",
      color: COLORS[map.nodes.filter(node => node.parent === null).length % COLORS.length],
      side: "right", collapsed: false, position,
    },
  ] });
}

export function addIdea(map, parentId, id) {
  const parent = map.nodes.find(node => node.id === parentId);
  if (!parent) throw new Error("Choose an existing parent idea.");
  const side = parent.parent === null ? (childrenOf(map, parentId).length % 2 ? "left" : "right") : branchSide(map, parentId);
  const color = parent.parent === null ? COLORS[childrenOf(map, parentId).length % COLORS.length] : parent.color;
  return validateMap({ ...map, nodes: [
    ...map.nodes.map(node => node.id === parentId ? { ...node, collapsed: false } : node),
    { id, parent: parentId, text: "New idea", color, side, collapsed: false },
  ] });
}

export function moveBranch(map, id, parentId) {
  const node = map.nodes.find(item => item.id === id);
  if (!node || node.id === rootOf(map).id) throw new Error("The central idea cannot be moved under another idea.");
  if (id === parentId || descendants(map, id).has(parentId)) throw new Error("An idea cannot be moved inside its own branch.");
  if (!map.nodes.some(item => item.id === parentId)) throw new Error("Choose an existing parent idea.");
  const side = branchSide(map, id);
  const moved = { ...map, nodes: [
    ...map.nodes.filter(item => item.id !== id).map(item => item.id === parentId ? { ...item, collapsed: false } : item),
    { ...node, parent: parentId, side },
  ] };
  return validateMap(resetPositions(moved, new Set([id, ...descendants(map, id)])));
}

export function resetPositions(map, ids) {
  return { ...map, nodes: map.nodes.map(node => {
    if (ids && !ids.has(node.id)) return node;
    const copy = { ...node };
    delete copy.position;
    return copy;
  }) };
}

export function positionBranch(map, id, x, y, graph = layoutMap(map)) {
  const current = graph.nodes.find(node => node.id === id);
  if (!current) throw new Error("Choose a visible idea to move.");
  const dx = x - current.x;
  const dy = y - current.y;
  const branch = descendants(map, id);
  return validateMap({ ...map, nodes: map.nodes.map(node => {
    if (node.id === id) return { ...node, position: { x, y } };
    if (branch.has(node.id) && node.position) {
      return { ...node, position: { x: node.position.x + dx, y: node.position.y + dy } };
    }
    return node;
  }) });
}

export function removeBranch(map, id) {
  const node = map.nodes.find(item => item.id === id);
  if (!node || node.id === rootOf(map).id) throw new Error("The central idea cannot be deleted.");
  const removed = descendants(map, id);
  removed.add(id);
  return { ...map, nodes: map.nodes.filter(item => !removed.has(item.id)) };
}

function wrapLabel(text, measureText) {
  const lines = [];
  let line = "";
  for (const word of text.split(/\s+/)) {
    if (line && measureText(`${line} ${word}`) > 172) { lines.push(line); line = ""; }
    const chars = Array.from(word);
    while (measureText(chars.join("")) > 172) {
      let count = 1;
      while (count < chars.length && measureText(chars.slice(0, count + 1).join("")) <= 172) count++;
      lines.push(chars.splice(0, count).join(""));
    }
    const tail = chars.join("");
    line = line ? `${line} ${tail}` : tail;
  }
  if (line) lines.push(line);
  return lines;
}

export function layoutMap(map, measureText = text => Array.from(text).length * 8) {
  const roots = map.nodes.filter(node => node.parent === null);
  const sizes = new Map();
  const children = new Map(map.nodes.map(node => [node.id, childrenOf(map, node.id)]));
  const measure = node => {
    const lines = wrapLabel(node.text, measureText);
    const height = Math.max(54, 24 + lines.length * 19);
    const kids = node.collapsed ? [] : children.get(node.id);
    const span = Math.max(height, kids.reduce((sum, child) => sum + measure(child), 0) + Math.max(0, kids.length - 1) * 20);
    sizes.set(node.id, { lines, height, span });
    return span;
  };
  roots.forEach(measure);
  const nodes = [];
  const edges = [];
  const place = (node, x, y, depth, direction) => {
    x = node.position?.x ?? x;
    y = node.position?.y ?? y;
    const size = sizes.get(node.id);
    const root = node.parent === null;
    nodes.push({ ...node, x, y, depth, width: root ? 208 : 196, height: size.height, lines: size.lines });
    const kids = node.collapsed ? [] : children.get(node.id);
    const groups = root ? [kids.filter(child => child.side === "left"), kids.filter(child => child.side === "right")] : [kids];
    for (const group of groups) {
      const span = group.reduce((sum, child) => sum + sizes.get(child.id).span, 0) + Math.max(0, group.length - 1) * 20;
      let cursor = y - span / 2;
      for (const child of group) {
        const sign = root ? (child.side === "left" ? -1 : 1) : direction;
        const childY = cursor + sizes.get(child.id).span / 2;
        const childX = x + sign * (root ? 270 : 264);
        edges.push({ parent: node.id, child: child.id, direction: sign, color: child.color });
        place(child, childX, childY, depth + 1, sign);
        cursor += sizes.get(child.id).span + 20;
      }
    }
  };
  let nextY = 0;
  roots.forEach((root, index) => {
    const start = nodes.length;
    place(root, 0, index ? nextY + sizes.get(root.id).span / 2 : 0, 0, 1);
    nextY = Math.max(nextY, ...nodes.slice(start).map(node => node.y + node.height / 2)) + 120;
  });
  const left = Math.min(...nodes.map(node => node.x - node.width / 2)) - 40;
  const top = Math.min(...nodes.map(node => node.y - node.height / 2)) - 40;
  const right = Math.max(...nodes.map(node => node.x + node.width / 2)) + 40;
  const bottom = Math.max(...nodes.map(node => node.y + node.height / 2)) + 40;
  return { nodes, edges, bounds: { x: left, y: top, width: right - left, height: bottom - top } };
}
