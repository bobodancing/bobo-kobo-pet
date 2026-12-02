/* ES5 and XHR for the Kobo's built-in browser. */
(function () {
  "use strict";

  var picker = document.getElementById("pet-picker");
  var sprite = document.getElementById("pet-frame");
  var motion = document.getElementById("motion");
  var demo = /(?:^|[?&])demo=1(?:&|$)/.test(location.search);
  var states = {
    idle: ["待機", "我在這裡等你。"],
    working: ["工作中", "Codex 正在處理任務。"],
    waiting_approval: ["等你回覆", "有一件事需要你確認。"],
    done: ["已完成", "Codex 已結束這輪任務。"],
    failed: ["需處理", "執行遇到問題。"],
    offline: ["離線", "暫時連不上工作台。"]
  };
  var activePack;
  var packs = {};
  var current = {status: "idle"};
  var poseState;
  var poseTimer;
  var lastRender;
  var language = document.documentElement.getAttribute("data-language");
  var latestReport;
  var lastCelebrated = demo ? null : load("completion");
  var lastContact = +new Date();

  function load(name) {
    try {
      return JSON.parse(localStorage.getItem("kobo-desk-pet." + name));
    } catch (error) {
      return null;
    }
  }

  function save(name, value) {
    try {
      localStorage.setItem("kobo-desk-pet." + name, JSON.stringify(value));
    } catch (error) {
      // The display can also run in a browser that forbids local storage.
    }
  }

  function getJson(path, complete) {
    var xhr = new XMLHttpRequest();
    var timeout;
    var finished = false;

    function finish(data) {
      if (finished) { return; }
      finished = true;
      clearTimeout(timeout);
      complete(data);
    }

    xhr.onreadystatechange = function () {
      if (xhr.readyState !== 4 || finished) { return; }
      var data = null;
      if (xhr.status === 200) {
        try { data = JSON.parse(xhr.responseText); } catch (error) {}
      }
      finish(data);
    };
    try {
      xhr.open("GET", path + (path.indexOf("?") < 0 ? "?" : "&") + "t=" + (+new Date()), true);
      xhr.send(null);
      if (!finished) {
        timeout = setTimeout(function () {
          finish(null);
          xhr.abort();
        }, 5000);
      }
    } catch (error) {
      finish(null);
    }
  }

  function tr(text) {
    return language === "en" && window.BOBO_EN && window.BOBO_EN[text] || text;
  }

  function setText(id, value) {
    var node = document.getElementById(id);
    if (node.textContent !== value) { node.textContent = value; }
  }

  function showPose(state, celebrate) {
    clearTimeout(poseTimer);
    if (!activePack) { return; }
    var frames = activePack.poses[state];
    var canMove = motion.checked && !current.stale;

    function frame(index, x, y) {
      var src = frames[index % frames.length];
      if (sprite.getAttribute("src") !== src) { sprite.setAttribute("src", src); }
      sprite.style.left = x + "px";
      sprite.style.top = y + "px";
    }

    function twitch() {
      frame(1, state === "idle" ? 9 : 6, state === "working" ? -6 : -2);
      poseTimer = setTimeout(function () {
        frame(0, 0, 0);
        poseTimer = setTimeout(twitch, state === "working" ? 6500 : 14000);
      }, 850);
    }

    frame(0, 0, 0);
    if (canMove && celebrate) {
      frame(0, 0, -13);
      poseTimer = setTimeout(function () { frame(0, 0, 0); }, 900);
    } else if (canMove && (state === "idle" || state === "working")) {
      poseTimer = setTimeout(twitch, state === "idle" ? 9000 : 350);
    }
  }

  function show(data, redrawPet) {
    var status = Object.prototype.hasOwnProperty.call(states, data.status)
      ? data.status : "offline";
    current = data;
    if (!demo && status === "done" && data.message && data.completion) {
      if (!latestReport || data.completion !== latestReport.completion) {
        latestReport = data;
        save("report." + language, data);
      }
    }
    var report = status === "idle" && latestReport ? latestReport : data;
    var steps = Array.isArray(report.steps) ? report.steps : [];
    var done = 0;
    var step = "";
    for (var i = 0; i < steps.length; i += 1) {
      if (steps[i].state === "done") { done += 1; }
      if (steps[i].state === "active" || steps[i].state === "failed") {
        step = steps[i].label;
      }
    }
    var key = JSON.stringify([status, data.stale, report]);
    if (key !== lastRender) {
      setText("state", tr(states[status][0]));
      setText("freshness", data.stale ? tr("進度待更新") : "");
      setText("headline", report.title || tr(states[status][1]));
      setText("message", report === data ? (report.reply_preview || report.message || "") :
        (tr("上次回報") + "  " + (report.message || "")));
      setText("step", steps.length ? tr("進度") + " " + done + " / " + steps.length +
        (step ? "　" + step : "") : "");
      setText("project", report.project || "");
      setText("updated", report.updated || "");
      lastRender = key;
    }
    var celebrate = activePack && status === "done" && data.completion &&
      data.completion !== lastCelebrated;
    if (celebrate) {
      lastCelebrated = data.completion;
      if (!demo) { save("completion", lastCelebrated); }
    }
    var poseKey = status + (data.stale ? "-stale" : "");
    if (redrawPet || poseState !== poseKey || celebrate) {
      showPose(status, celebrate);
      poseState = poseKey;
    }
  }

  function choose(id) {
    if (!Object.prototype.hasOwnProperty.call(packs, id)) { return; }
    activePack = packs[id];
    picker.value = id;
    sprite.alt = tr(activePack.name);
    setText("pet-name", sprite.alt);
    save("pet", id);
    show(current, true);
  }

  function catalog() {
    getJson("catalog.json", function (list) {
      if (!Array.isArray(list) || !list.length) {
        setText("pet-name", tr("找不到寵物素材"));
        setTimeout(catalog, 15000);
        return;
      }
      for (var i = 0; i < list.length; i += 1) {
        var pet = list[i];
        packs[pet.id] = pet;
        var option = document.createElement("option");
        option.value = pet.id;
        option.textContent = tr(pet.name);
        picker.appendChild(option);
      }
      var preferred = load("pet");
      choose(Object.prototype.hasOwnProperty.call(packs, preferred)
        ? preferred : list[0].id);
      if (list.length > 1) {
        document.getElementById("pet-options").removeAttribute("hidden");
      }
    });
  }

  function poll() {
    getJson("status.json?lang=" + language, function (data) {
      if (data && data.status) {
        lastContact = +new Date();
        show(data, false);
      } else if (+new Date() - lastContact > 25000) {
        show({status: "offline"}, false);
      }
      setTimeout(poll, 2500);
    });
  }

  function example(status) {
    var payload = {status: status, project: "Range Strat"};
    var steps = [{label: tr("檢查行情資料"), state: "done"},
      {label: tr("樣本外回測"), state: "pending"}, {label: tr("輸出驗收報告"), state: "pending"}];
    if (status === "idle") {
      payload.project = "";
    } else {
      payload.title = tr("M8 樣本外驗收");
      payload.steps = steps;
      if (status === "working") {
        steps[1].state = "active";
        payload.message = tr("行情資料整理好了。我正在算費後績效。");
      } else if (status === "waiting_approval") {
        steps[1].state = "active";
        payload.message = tr("有一段行情少了資料，等你決定怎麼處理。");
      } else {
        steps[1].state = steps[2].state = "done";
        payload.completion = String(+new Date());
        payload.message = tr("回測跑完了。費後績效與最大回撤已寫入報告，等你驗收。");
      }
    }
    show(payload, false);
  }

  picker.onchange = function () { choose(picker.value); };
  var setting = load("motion");
  if (typeof setting === "boolean") { motion.checked = setting; }
  motion.onchange = function () {
    save("motion", motion.checked);
    show(current, true);
  };
  function start(selected) {
    language = selected === "en" ? "en" : "zh-TW";
    document.documentElement.lang = language === "en" ? "en" : "zh-Hant";
    document.title = tr(document.title);
    var texts = document.querySelectorAll("[data-i18n]");
    var labels = document.querySelectorAll("[data-i18n-label]");
    var i;
    for (i = 0; i < texts.length; i += 1) {
      texts[i].textContent = tr(texts[i].textContent);
    }
    for (i = 0; i < labels.length; i += 1) {
      labels[i].setAttribute("aria-label", tr(labels[i].getAttribute("aria-label")));
    }
    latestReport = demo ? null : load("report." + language);
    catalog();
    if (demo) {
      var controls = document.getElementById("demo-controls");
      controls.removeAttribute("hidden");
      controls.onclick = function (event) {
        var status = event.target.getAttribute("data-demo");
        if (status) { example(status); }
      };
      example("working");
    } else {
      poll();
    }
  }
  if (language) {
    start(language);
  } else {
    getJson("language.json", function (data) { start(data && data.language); });
  }
}());
