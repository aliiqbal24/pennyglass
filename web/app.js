"use strict";
const $ = (s) => document.querySelector(s),
  money = (c) => (c < 0 ? "−" : "") + "$" + (Math.abs(c) / 100).toFixed(2),
  delta = (row) => row[2] + row[3] + row[4] - row[1],
  fmt = (n) => n.toLocaleString("en-US"),
  keys = Object.keys(receipt.branches).sort(),
  names = ["Truncate", "Balance globally", "Keep cents local"],
  colors = ["#89baf1", "#769888", "#ff915b"],
  ledger = keys.map((k) => JSON.parse(receipt.branches[k].ledger));
let choice = 1,
  idx = 0,
  chosenBad = 1,
  previous = null;
const totals = ledger.map((rows, j) => {
  const result = [0, 0, 0];
  let net = 0;
  for (const row of rows) {
    let d = delta(row);
    result[1 + Math.sign(d)]++;
    net += d;
  }
  if (
    result[0] + result[2] !==
    receipt.branches[keys[j]].checks["02-invoice"].failed
  )
    throw Error("Receipt disagrees with recount.");
  return { result, net };
});
const pad = $("#dots"),
  ctx = pad.getContext("2d");
function setBranch(j) {
  choice = j;
  if (j !== 2) chosenBad = j;
  const { result, net } = totals[j];
  $("#net").textContent = money(net);
  document
    .querySelectorAll("#picks button")
    .forEach((b, i) => b.setAttribute("aria-pressed", String(i === j)));
  $("#counts").textContent = fmt(ledger[j].length) + " invoices";
  ctx.clearRect(0, 0, pad.width, pad.height);
  ledger[j].forEach((row, i) => {
    ctx.fillStyle = colors[1 + Math.sign(delta(row))];
    ctx.beginPath();
    ctx.arc(
      (i % 96) * 12 + 6,
      Math.floor(i / 96) * 12 + 6,
      4.2,
      0,
      Math.PI * 2,
    );
    ctx.fill();
  });
  $("#legend").innerHTML = [2, 0, 1]
    .map(
      (k) =>
        '<span><i style="background:' +
        colors[k] +
        '"></i>' +
        fmt(result[k]) +
        " " +
        ["low", "exact", "high"][k] +
        "</span>",
    )
    .join("");
  pick(idx);
}
function pick(i) {
  idx = (i + 6144) % 6144;
  let row = ledger[choice][idx],
    diff = delta(row),
    ref = row[1];
  $("#halo").style.left = (((idx % 96) + 0.5) * 100) / 96 + "%";
  $("#halo").style.top = ((Math.floor(idx / 96) + 0.5) * 100) / 64 + "%";
  $("#invoice").value = row[0];
  $("#original").textContent = money(ref);
  $("#scheduled").textContent = money(ref + diff);
  $("#split").innerHTML = row
    .slice(2)
    .map(
      (v, n) =>
        "<span><small>PART 0" + (n + 1) + "</small>" + money(v) + "</span>",
    )
    .join("");
  $("#message").textContent =
    diff > 0
      ? ref < 0
        ? "Refund too small"
        : "Overcharged"
      : diff < 0
        ? ref < 0
          ? "Refund too large"
          : "Undercharged"
        : "Exact match";
  $("#diff").textContent = (diff > 0 ? "+" : "") + money(diff);
  $(".balance").className =
    "line balance " + (diff > 0 ? "positive" : diff < 0 ? "negative" : "");
  $("#explanation").textContent = [
    diff
      ? "Integer division drops " +
        Math.abs(diff) +
        "¢ from this " +
        (ref < 0 ? "refund." : "invoice.")
      : "This amount divides evenly by three. No cents were lost.",
    "The batch had $56.09 left over. The first 5,609 payments got a penny each, regardless of who owed it.",
    "The extra cents stay on the original invoice. Refunds keep their sign, too.",
  ][choice];
  $("#resolve").textContent =
    choice === 2
      ? "Compare with " + names[chosenBad].toLowerCase() + " →"
      : "See the corrected payments →";
  pad.setAttribute(
    "aria-label",
    "Invoice " +
      (idx + 1) +
      ", " +
      $("#message").textContent +
      ". Arrow keys browse the invoice grid.",
  );
}
for (const [i, name] of names.entries()) {
  const btn = document.createElement("button");
  const { result } = totals[i];
  btn.innerHTML =
    "<b>" +
    name +
    "</b><small>" +
    fmt(result[0] + result[2]) +
    " wrong</small>";
  btn.onclick = () => setBranch(i);
  $("#picks").append(btn);
}
pad.addEventListener("click", (e) => {
  const r = pad.getBoundingClientRect(),
    x = Math.min(95, Math.floor(((e.clientX - r.left) * 96) / r.width)),
    y = Math.min(63, Math.floor(((e.clientY - r.top) * 64) / r.height));
  pick(x + 96 * y);
});
pad.onkeydown = (e) => {
  const d = { ArrowRight: 1, ArrowLeft: -1, ArrowUp: -96, ArrowDown: 96 }[
    e.key
  ];
  if (d !== undefined) {
    e.preventDefault();
    pick(idx + d);
  }
};
$("#back").onclick = () => pick(idx - 1);
$("#next").onclick = () => pick(idx + 1);
$("#resolve").onclick = () => setBranch(choice === 2 ? chosenBad : 2);
$("#refund").onclick = () => {
  const n = ledger[choice].findIndex(
    (r, i) => i > idx && r[1] < 0 && (choice === 2 || delta(r) !== 0),
  );
  pick(
    n >= 0
      ? n
      : ledger[choice].findIndex(
          (r) => r[1] < 0 && (choice === 2 || delta(r) !== 0),
        ),
  );
};
$("#invoice").onchange = (e) =>
  pick(
    Math.max(1, Math.min(6144, Math.floor(e.target.valueAsNumber) || idx + 1)) -
      1,
  );
$("#invoice").onkeydown = (e) => {
  if (e.key === "Enter") e.target.blur();
};
$("#sql").onclick = () => {
  $("#code").textContent = queries["candidates/" + keys[choice]].trim();
  $("#check").textContent = queries["checks/02-invoice"].trim();
  $("#sqlName").textContent = names[choice];
  $("#queries").showModal();
};
$(".watch").onclick = () => {
  $("#film").showModal();
  $("video")
    .play()
    .catch(() => {});
};
$("#film").onclose = () => $("video").pause();
for (const b of document.querySelectorAll(".close"))
  b.onclick = () => b.closest("dialog").close();
const log = receipt.events,
  finish = log.at(-1).ms;
function update(t) {
  const stages = log.filter((e) => e.ms <= t),
    active = (a) => stages.some((e) => e.action === a);
  $("#clock").textContent = (t / 1000).toFixed(2) + "s";
  $("#progress").style.width = (100 * t) / finish + "%";
  if (previous === stages.length) return;
  previous = stages.length;
  let info = [
    [
      "Boot guest",
      active("LIVE") ? receipt.source.slice(0, 15) : "Preparing image…",
    ],
  ];
  if (active("HEAP WITNESS"))
    info.push(["Heap witness", receipt.base.heap.slice(0, 15)]);
  if (active("CAPTURE"))
    info.push(["Point captured", receipt.capture_ms + " ms"]);
  if (active("SOURCE COMMIT"))
    info.push(["Source commit", receipt.source_after.file.slice(0, 15)]);
  for (const k of keys)
    if (active("FORK " + k)) {
      const branch = receipt.branches[k],
        done = active(branch.verdict.toUpperCase() + " " + k);
      info.push([
        k,
        done
          ? branch.verdict.toUpperCase() +
            " · " +
            branch.ready_ms +
            " ms to run"
          : "Running…",
      ]);
    }
  if (active("SOURCE INTACT"))
    info.push(["Source intact", receipt.source_final.file.slice(0, 15)]);
  if (active("RETIRED")) info.push(["Remaining", "0 resources"]);
  $("#replay").replaceChildren(
    ...info.map(([k, v]) => {
      let d = document.createElement("div"),
        s = document.createElement("span");
      d.textContent = k;
      s.textContent = v;
      if (v.startsWith("FAIL")) s.className = "error";
      d.append(s);
      return d;
    }),
  );
}
let animation;
$("#play").onclick = () => {
  if (animation) {
    cancelAnimationFrame(animation);
    animation = null;
    update(finish);
    $("#play").textContent = "↻ Replay 9.2 seconds";
    return;
  }
  const start = performance.now();
  $("#play").textContent = "Skip to results →";
  function tick(now) {
    const elapsed = Math.min(finish, Math.max(0, now - start));
    update(elapsed);
    if (elapsed < finish) animation = requestAnimationFrame(tick);
    else {
      animation = null;
      $("#play").textContent = "↻ Replay 9.2 seconds";
    }
  }
  animation = requestAnimationFrame(tick);
};
setBranch(1);
update(finish);
