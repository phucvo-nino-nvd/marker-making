"use strict";

// Shared controls for both pages. Each one wraps the native element, which stays
// the source of truth: page code keeps reading and writing value, disabled and
// options, and keeps listening for input and change. Without this file the
// native controls still work.
(() => {
  const glyph = d => `<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="${d}"/></svg>`;
  const icons = {
    minus: glyph("M6 12h12"), plus: glyph("M6 12h12M12 6v12"),
    up: glyph("M7 14l5-5 5 5"), down: glyph("M7 10l5 5 5-5"),
    check: glyph("M5 12.500l4.500 4.500L19 7.500"), search: glyph("M17 11a6 6 0 1 1-12 0 6 6 0 0 1 12 0M15.500 15.500 20 20")
  };
  const fire = (node, type) => node.dispatchEvent(new Event(type, { bubbles: true }));

  // Setting a property fires no event, so watch the setter to keep the shell in step.
  function watch(node, names, after) {
    for (const name of names) {
      const native = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(node), name);
      Object.defineProperty(node, name, {
        configurable: true,
        get() { return native.get.call(node); },
        set(value) { native.set.call(node, value); after(); }
      });
    }
  }

  /* Number field: − value + (or slim arrows where the value needs the room). */
  function stepper(input) {
    input.dataset.ui = "";
    const slim = input.dataset.stepper === "slim";
    const shell = document.createElement("span");
    shell.className = "stepper" + (slim ? " slim" : "");
    input.before(shell);
    const button = (dir, icon, name) => {
      const node = document.createElement("button");
      node.type = "button";
      node.tabIndex = -1;
      node.className = dir < 0 ? "less" : "more";
      node.innerHTML = icon;
      node.setAttribute("aria-label", name);
      let timer = 0, moved = false;
      const step = () => { if (move(dir)) moved = true; };
      const end = () => {
        clearTimeout(timer);
        timer = 0;
        if (moved) { moved = false; fire(input, "change"); }
      };
      node.onpointerdown = e => {
        if (e.button || input.disabled) return;
        e.preventDefault();
        node.setPointerCapture(e.pointerId);
        step();
        let wait = 380;
        const again = () => { step(); wait = Math.max(45, wait * .82); timer = setTimeout(again, wait); };
        timer = setTimeout(again, wait);
      };
      node.onpointerup = node.onpointercancel = node.onlostpointercapture = end;
      // Assistive tools and scripts click without a pointer.
      node.onclick = e => { if (!e.detail && !input.disabled) { step(); end(); } };
      return node;
    };
    const less = button(-1, slim ? icons.down : icons.minus, "Giảm"), more = button(1, slim ? icons.up : icons.plus, "Tăng");
    shell.append(less, input, more);

    // A field that may stay empty means "automatic". Its first step starts from the
    // suggestion in the placeholder, and going below the minimum empties it again.
    const automatic = () => !input.required && input.placeholder !== "";
    function move(dir) {
      const size = Number(input.dataset.step || (input.step !== "any" && input.step)) || 1;
      const low = input.min === "" ? -Infinity : Number(input.min), high = input.max === "" ? Infinity : Number(input.max);
      const before = input.value;
      if (before === "") {
        const hint = Number(input.placeholder);
        if (automatic() && dir < 0 && !hint) return false;
        input.value = Math.min(high, input.placeholder !== "" && Number.isFinite(hint) ? hint + dir * size : Math.max(low, size, 0));
      } else {
        const next = +(input.valueAsNumber + dir * size).toFixed(6);
        if (automatic() && (next < low || next <= 0)) input.value = "";
        else input.value = Math.max(low, Math.min(high, next));
      }
      if (input.value === before) return false;
      shell.classList.remove("bump-up", "bump-down");
      void shell.offsetWidth;
      shell.classList.add(dir > 0 ? "bump-up" : "bump-down");
      fire(input, "input");
      return true;
    }
  }

  /* Select: a button and a listbox in the top layer, so no panel can clip it. */
  let serial = 0;
  function dropdown(select) {
    select.dataset.ui = "";
    const id = "list" + ++serial;
    const shell = document.createElement("span"), button = document.createElement("button"), pop = document.createElement("div");
    shell.className = "select";
    button.type = "button";
    button.className = "select-button";
    button.innerHTML = `<i class="tint" hidden></i><span class="select-label"></span>${icons.down}`;
    for (const [k, v] of Object.entries({ role: "combobox", "aria-haspopup": "listbox", "aria-expanded": "false", "aria-controls": id })) button.setAttribute(k, v);
    pop.className = "select-pop";
    pop.popover = "auto";
    pop.innerHTML = `<label class="select-search" hidden>${icons.search}<input type="text" placeholder="Tìm…" aria-label="Tìm trong danh sách" autocomplete="off" spellcheck="false"></label>
      <ul role="listbox" id="${id}"></ul><p class="select-none" hidden>Không có mục phù hợp</p>`;
    const [box, list, none] = pop.children, search = box.querySelector("input");
    const name = select.getAttribute("aria-label") || (select.labels?.[0]?.textContent || "").trim().split("\n")[0].trim();
    select.before(shell);
    shell.append(button, select, pop);
    select.classList.add("select-native");
    select.tabIndex = -1;
    select.setAttribute("aria-hidden", "true");
    select.addEventListener("focus", () => button.focus());

    let active = -1, typed = "", typedAt = 0;
    const paint = (node, option) => {
      node.style.background = option?.dataset.tint || "";
      node.hidden = !option?.dataset.tint;
    };
    function sync() {
      const option = select.selectedOptions[0];
      const text = option?.textContent || "";
      button.querySelector(".select-label").textContent = text;
      paint(button.querySelector(".tint"), option);
      button.classList.toggle("placeholder", !!option && option.value === "" && select.dataset.empty === undefined);
      button.setAttribute("aria-label", name ? `${name}: ${text}` : text);
      button.disabled = select.disabled;
      if (pop.matches(":popover-open")) fill();
    }
    watch(select, ["value", "selectedIndex", "disabled"], sync);
    select.addEventListener("change", sync);
    new MutationObserver(sync).observe(select, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["disabled"] });

    const plain = text => text.normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/đ/gi, "d").toLowerCase();
    const items = () => [...list.children];
    function fill() {
      const query = plain(search.value.trim());
      list.replaceChildren(...[...select.options].flatMap((option, index) => {
        if (option.value === "" && button.classList.contains("placeholder")) return [];
        if (query && !plain(option.textContent + " " + (option.dataset.note || "")).includes(query)) return [];
        const li = document.createElement("li");
        li.id = `${id}-${index}`;
        li.dataset.index = index;
        li.setAttribute("role", "option");
        li.setAttribute("aria-selected", index === select.selectedIndex);
        if (option.disabled) li.setAttribute("aria-disabled", "true");
        li.innerHTML = `<i class="tint"></i><span></span><small></small>${icons.check}`;
        paint(li.firstElementChild, option);
        li.children[1].textContent = option.textContent;
        li.children[2].textContent = option.dataset.note || "";
        return li;
      }));
      none.hidden = list.children.length > 0;
      const chosen = items().findIndex(li => +li.dataset.index === select.selectedIndex);
      mark(chosen < 0 ? 0 : chosen);
    }
    function mark(index, scroll = true) {
      const all = items();
      active = all.length ? Math.max(0, Math.min(all.length - 1, index)) : -1;
      all.forEach((li, i) => li.classList.toggle("active", i === active));
      const current = all[active];
      for (const node of [button, search]) current ? node.setAttribute("aria-activedescendant", current.id) : node.removeAttribute("aria-activedescendant");
      if (scroll) current?.scrollIntoView({ block: "nearest" });
    }
    function open() {
      if (select.disabled || pop.matches(":popover-open")) return;
      search.value = "";
      box.hidden = select.options.length <= 9;
      pop.showPopover();
      fill();
      place();
      if (!box.hidden) search.focus({ preventScroll: true });
    }
    function place() {
      const at = button.getBoundingClientRect(), width = Math.min(Math.max(at.width, 176), innerWidth - 16);
      pop.style.minWidth = `${width}px`;
      pop.style.maxWidth = `${Math.min(400, innerWidth - 16)}px`;
      const below = innerHeight - at.bottom - 14, above = at.top - 14, up = below < 220 && above > below;
      pop.style.maxHeight = `${Math.min(340, up ? above : below)}px`;
      pop.classList.toggle("up", up);
      const size = pop.getBoundingClientRect();
      pop.style.left = `${Math.max(8, Math.min(at.left, innerWidth - size.width - 8))}px`;
      pop.style.top = up ? `${at.top - 6 - pop.offsetHeight}px` : `${at.bottom + 6}px`;
      items()[active]?.scrollIntoView({ block: "nearest" });
    }
    const close = () => pop.matches(":popover-open") && pop.hidePopover();
    function pick(li) {
      if (!li || li.getAttribute("aria-disabled")) return;
      const index = +li.dataset.index, changed = index !== select.selectedIndex;
      close();
      button.focus({ preventScroll: true });
      if (!changed) return;
      select.selectedIndex = index;
      fire(select, "input");
      fire(select, "change");
    }
    let closedAt = -Infinity;
    pop.addEventListener("toggle", e => {
      button.setAttribute("aria-expanded", e.newState === "open");
      if (e.newState === "closed") closedAt = performance.now();
    });
    // The press that closes the list by light dismiss must not open it again.
    button.onclick = () => performance.now() - closedAt < 180 ? undefined : pop.matches(":popover-open") ? close() : open();
    list.onpointermove = e => {
      const li = e.target.closest("li");
      if (li) mark(items().indexOf(li), false);
    };
    list.onclick = e => pick(e.target.closest("li"));
    search.oninput = () => { fill(); mark(0); };
    shell.addEventListener("keydown", e => {
      const opened = pop.matches(":popover-open");
      const { key } = e;
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (!opened) {
        if (!["ArrowDown", "ArrowUp", "Enter", " "].includes(key)) return;
        open();
      } else if (key === "ArrowDown") mark(active + 1);
      else if (key === "ArrowUp") mark(active - 1);
      else if (key === "PageDown") mark(active + 8);
      else if (key === "PageUp") mark(active - 8);
      else if (key === "Home" && e.target !== search) mark(0);
      else if (key === "End" && e.target !== search) mark(Infinity);
      else if (key === "Enter" || (key === " " && e.target !== search)) pick(items()[active]);
      else if (key === "Escape") { close(); button.focus({ preventScroll: true }); }
      else if (key === "Tab") { close(); return; }
      else if (key.length === 1 && e.target !== search) {
        typed = performance.now() - typedAt > 700 ? key : typed + key;
        typedAt = performance.now();
        const found = items().findIndex(li => plain(li.children[1].textContent).startsWith(plain(typed)));
        if (found >= 0) mark(found);
      } else { e.stopPropagation(); return; }
      e.preventDefault();
      e.stopPropagation();
    });
    addEventListener("scroll", e => { if (!pop.contains(e.target)) close(); }, true);
    addEventListener("resize", close);
    sync();
  }

  function slider(input) {
    input.dataset.ui = "";
    const sync = () => input.style.setProperty("--fill", `${100 * (input.value - input.min) / (input.max - input.min)}%`);
    watch(input, ["value"], sync);
    input.addEventListener("input", sync);
    sync();
  }

  const build = root => {
    for (const node of root.querySelectorAll("input[type=number]:not([data-ui])")) stepper(node);
    for (const node of root.querySelectorAll("select:not([data-ui]):not(.sr)")) dropdown(node);
    for (const node of root.querySelectorAll("input[type=range]:not([data-ui])")) slider(node);
  };
  build(document);
  new MutationObserver(records => {
    for (const { addedNodes } of records) for (const node of addedNodes) if (node instanceof HTMLElement) build(node.parentNode || node);
  }).observe(document.body, { childList: true, subtree: true });

  /* Tooltip: replaces the browser's title bubble, with optional key hints. */
  const tip = document.createElement("div");
  tip.className = "tip";
  tip.popover = "manual";
  tip.setAttribute("role", "tooltip");
  document.body.append(tip);
  let owner = null, delay = 0;
  function hide() {
    clearTimeout(delay);
    owner = null;
    if (tip.matches(":popover-open")) tip.hidePopover();
  }
  function show(text, keys) {
    tip.textContent = text;
    for (const key of (keys || "").split(" ").filter(Boolean)) tip.append(Object.assign(document.createElement("kbd"), { textContent: key }));
    if (tip.matches(":popover-open")) tip.hidePopover();
    tip.showPopover();
  }
  function beside(node) {
    const at = node.getBoundingClientRect(), { width, height } = tip.getBoundingClientRect();
    const below = at.top < height + 14;
    tip.classList.toggle("below", below);
    const left = Math.max(8, Math.min(innerWidth - width - 8, at.left + at.width / 2 - width / 2));
    tip.style.left = `${left}px`;
    tip.style.top = `${below ? at.bottom + 9 : at.top - height - 9}px`;
    tip.style.setProperty("--point", `${Math.max(12, Math.min(width - 12, at.left + at.width / 2 - left))}px`);
  }
  function follow(e) {
    const { width, height } = tip.getBoundingClientRect();
    tip.style.left = `${Math.min(innerWidth - width - 8, e.clientX + 14)}px`;
    tip.style.top = `${e.clientY + height + 26 > innerHeight ? e.clientY - height - 12 : e.clientY + 18}px`;
  }
  // Take over a title when it is first needed. Icon buttons keep it as their name.
  function claim(node) {
    if (node.hasAttribute("title")) {
      const text = node.getAttribute("title");
      node.removeAttribute("title");
      node.dataset.tip = text;
      if (!node.textContent.trim() && !node.hasAttribute("aria-label")) node.setAttribute("aria-label", text);
    }
    return node.dataset.tip;
  }
  function want(node, wait) {
    if (node === owner) return;
    hide();
    const text = claim(node);
    if (!text) return;
    owner = node;
    delay = setTimeout(() => {
      if (!node.isConnected) return;
      tip.classList.remove("free");
      show(text, node.dataset.keys);
      beside(node);
    }, wait);
  }
  document.addEventListener("pointerover", e => {
    if (e.pointerType === "touch") return;
    const piece = e.target.closest?.("[data-label]");
    if (piece) {
      if (e.buttons) return hide();
      if (piece === owner) return;
      hide();
      owner = piece;
      tip.classList.add("free");
      show(piece.dataset.label);
      return follow(e);
    }
    const node = e.target.closest?.("[title], [data-tip]");
    node ? want(node, 320) : hide();
  });
  document.addEventListener("pointermove", e => { if (owner?.dataset.label && tip.matches(":popover-open")) e.buttons ? hide() : follow(e); });
  document.documentElement.addEventListener("pointerleave", hide);
  for (const type of ["pointerdown", "keydown", "wheel"]) document.addEventListener(type, hide, { capture: true, passive: true });
  document.addEventListener("focusin", e => {
    const node = e.target.closest?.("[title], [data-tip]");
    if (node && e.target.matches(":focus-visible")) want(node, 120);
  });
  document.addEventListener("focusout", hide);
})();
