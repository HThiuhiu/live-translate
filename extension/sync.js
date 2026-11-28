// Live Translate: KHỚP HÌNH.
//
// Tiếng Việt luôn ra sau lời gốc vài giây (phải nghe hết mẩu câu mới dịch được). Muốn người trong video mở miệng là
// nghe đúng câu tiếng Việt thì chỉ có 1 cách: giữ HÌNH trễ lại đúng bằng chừng đó. Script này làm việc đó:
//   - chụp từng khung hình của video đang phát, cất vào hàng đợi;
//   - vẽ lại khung của `delay` giây trước lên 1 tấm canvas phủ đúng chỗ video (nằm ngay trên video, dưới các nút).
// Tiếng thì app Live Translate lo: nó giữ tiếng gốc trễ theo và phát tiếng Việt đúng giờ.
// Chỉ chạy khi app đang dịch và mục "Khớp hình" đang bật; còn lại script không đụng gì vào trang.
(() => {
  if (window.__liveTranslateSync) return;
  window.__liveTranslateSync = true;

  const FPS = 30;                 // chụp tối đa chừng này khung / giây
  const BUDGET_PX = 400e6 / 4;    // tổng điểm ảnh đang giữ (~400 MB): video lớn thì giữ ở cỡ nhỏ hơn
  let delay = 0;                  // ms giữ trễ; 0 = không giữ
  let cur = null;                 // phiên đang giữ: { video, canvas, ctx, q, got, shown, fails, ... }
  let timer = 0;

  function mainVideo() {
    let best = null;
    let top = 0;
    for (const v of document.querySelectorAll("video")) {
      if (v.__ltSkip || v.readyState < 2 || !v.videoWidth) continue;
      const r = v.getBoundingClientRect();
      const area = r.width * r.height;
      if (area < 200 * 120) continue;
      const score = area * (!v.paused && !v.ended ? 4 : 1) * (v.muted || v.volume === 0 ? 0.25 : 1);
      if (score > top) {
        top = score;
        best = v;
      }
    }
    return best;
  }

  function frameSize(v) {
    const dpr = window.devicePixelRatio || 1;
    let w = Math.min(v.videoWidth, Math.round(v.clientWidth * dpr) || v.videoWidth);
    let h = Math.round((w * v.videoHeight) / v.videoWidth);
    const maxPx = BUDGET_PX / Math.max(1, (delay / 1000) * FPS);
    if (w * h > maxPx) {
      const k = Math.sqrt(maxPx / (w * h));
      w = Math.round(w * k);
      h = Math.round(h * k);
    }
    return { w: Math.max(2, w & ~1), h: Math.max(2, h & ~1) };
  }

  // Đặt canvas trùng khít hộp của video (cùng cha, cùng toạ độ), giữ kiểu co giãn của video.
  function place(c) {
    const v = c.video;
    const s = c.canvas.style;
    const cs = getComputedStyle(v);
    s.left = v.offsetLeft + "px";
    s.top = v.offsetTop + "px";
    s.width = v.offsetWidth + "px";
    s.height = v.offsetHeight + "px";
    s.objectFit = cs.objectFit;
    s.objectPosition = cs.objectPosition;
    s.transform = cs.transform === "none" ? "" : cs.transform;
    s.transformOrigin = cs.transformOrigin;
    s.borderRadius = cs.borderRadius;
    s.zIndex = cs.zIndex === "auto" ? "" : cs.zIndex;
  }

  function closeAll(q) {
    for (const f of q) f.bmp.close();
    q.length = 0;
  }

  function stop() {
    const c = cur;
    if (!c) return;
    cur = null;
    if (c.rvfc && c.video.cancelVideoFrameCallback) c.video.cancelVideoFrameCallback(c.rvfc);
    cancelAnimationFrame(c.raf);
    closeAll(c.q);
    c.canvas.remove();
  }

  function start(video) {
    stop();
    if (!video.requestVideoFrameCallback) return;
    const canvas = document.createElement("canvas");
    canvas.setAttribute("data-live-translate", "sync");
    canvas.style.cssText =
      "position:absolute;pointer-events:none;background:#000;margin:0;padding:0;border:0;display:block;max-width:none;max-height:none;";
    const c = { video, canvas, ctx: canvas.getContext("2d", { alpha: false }), q: [], got: 0, shown: 0, fails: 0, lastCap: -1, raf: 0, rvfc: 0 };
    cur = c;
    video.insertAdjacentElement("afterend", canvas);
    place(c);

    const onFrame = (now, meta) => {
      if (cur !== c) return;
      c.rvfc = video.requestVideoFrameCallback(onFrame);
      const t = meta.expectedDisplayTime || now;
      // Giới hạn số khung theo giờ của NỘI DUNG video (mediaTime), không theo giờ hiện lên màn hình: trên màn hình
      // 144-170 Hz giờ hiện bị làm tròn theo nhịp quét nên so bằng nó sẽ bỏ sót khung (đo: còn 24 / 30 khung).
      const mt = meta.mediaTime;
      if (mt >= c.lastCap && mt - c.lastCap < 1 / (FPS + 1)) return;
      c.lastCap = mt;
      const { w, h } = frameSize(video);
      createImageBitmap(video, { resizeWidth: w, resizeHeight: h, resizeQuality: "low" }).then(
        (bmp) => {
          if (cur !== c) return bmp.close();
          let i = c.q.length;
          while (i > 0 && c.q[i - 1].t > t) i--;       // giữ đúng thứ tự thời gian
          c.q.splice(i, 0, { t, bmp });
          if (++c.got === 1) {
            draw(bmp);                                  // khung đầu: hiện ngay làm ảnh tĩnh, khỏi đen màn hình
            beat();
          }
          const cap = (delay / 1000) * FPS * 1.5 + 30;   // tab bị ẩn thì không vẽ: không để hàng đợi phình
          while (c.q.length > cap) c.q.shift().bmp.close();
        },
        () => {
          // Video có khoá bản quyền (Netflix...) hoặc đang đổi nguồn: không chụp được. Thử mãi không được thì thôi.
          if (++c.fails > 60 && c.got === 0 && cur === c) {
            video.__ltSkip = true;
            stop();
          }
        }
      );
    };

    const draw = (bmp) => {
      if (canvas.width !== bmp.width || canvas.height !== bmp.height) {
        canvas.width = bmp.width;
        canvas.height = bmp.height;
      }
      c.ctx.drawImage(bmp, 0, 0);
    };

    const paint = (now) => {
      if (cur !== c) return;
      c.raf = requestAnimationFrame(paint);
      const due = now - delay;
      let f = null;
      while (c.q.length && c.q[0].t <= due) {
        if (f) f.bmp.close();
        f = c.q.shift();
      }
      if (f) {
        draw(f.bmp);
        f.bmp.close();
        c.shown++;
        c.lastShownT = f.t;
      }
    };

    c.rvfc = video.requestVideoFrameCallback(onFrame);
    c.raf = requestAnimationFrame(paint);
  }

  // Hỏi extension: app có đang dịch + cho khớp hình không. Kèm báo "tôi đang giữ trễ hình" để app khớp tiếng theo.
  async function beat() {
    let r = null;
    try {
      r = await chrome.runtime.sendMessage({ type: "lt-sync", holding: !!cur && cur.got > 0 });
    } catch (e) {
      // Extension vừa bị tải lại / gỡ: script cũ này mồ côi, dọn dẹp rồi nghỉ hẳn.
      clearInterval(timer);
      stop();
      return;
    }
    const want = r && r.on ? Math.round(r.delay * 1000) : 0;
    if (want !== delay) {
      delay = want;
      if (cur) closeAll(cur.q);
      if (!delay) stop();
    }
  }

  async function tick() {
    if (!cur && !document.querySelector("video")) return;      // trang không có video: không làm gì, không hỏi ai
    await beat();
    if (cur && (!cur.video.isConnected || cur.video.__ltSkip || document.fullscreenElement === cur.video)) stop();
    if (delay && !cur) {
      const v = mainVideo();
      if (v && document.fullscreenElement !== v) start(v);
    } else if (cur) {
      const v = mainVideo();
      if (v && v !== cur.video && !v.paused && cur.video.paused) start(v);   // trang đổi sang video khác
      else place(cur);
    }
  }

  chrome.runtime.onMessage.addListener((msg) => {
    if (msg && msg.type === "lt-poke") tick();
  });
  window.addEventListener("resize", () => cur && place(cur));
  document.addEventListener("fullscreenchange", () => setTimeout(tick, 100));
  timer = setInterval(tick, 1000);
  // Cho test tự động: đọc được trạng thái từ trang.
  document.documentElement.addEventListener("lt-sync-probe", () => {
    document.documentElement.dataset.ltSync = JSON.stringify(
      cur ? { delay, got: cur.got, shown: cur.shown, queued: cur.q.length, fails: cur.fails, w: cur.canvas.width, h: cur.canvas.height } : { delay }
    );
  });
})();
