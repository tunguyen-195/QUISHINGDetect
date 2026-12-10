"use strict";

const el = (id) => document.getElementById(id);
const video = el("video");
const notice = el("notice");
const image = el("image");
let stream = null;
let cameraRequest = 0;
let request = null;

const explanations = {
  decode_failed: "Đưa mã vào giữa khung hình, giữ máy ổn định và thử lại.",
  select_one_code: "Cắt ảnh hoặc di chuyển camera để chỉ còn một mã.",
  non_web: "Nội dung được hiển thị dạng văn bản.",
  invalid_url: "Cấu trúc liên kết nằm ngoài phạm vi hỗ trợ.",
  url_has_userinfo: "Liên kết có thông tin đăng nhập trong địa chỉ.",
  unsupported_host: "Tên máy chủ không có tên miền công khai được hỗ trợ.",
  model_unavailable: "Chế độ hiện tại chỉ giải mã.",
  static_model_score: "Điểm từ nội dung URL, không xác nhận trang đích an toàn.",
};

const errors = {
  empty_image: "Ảnh trống.",
  image_too_large: "Ảnh vượt quá 5 MB.",
  request_too_large: "Ảnh vượt quá 5 MB.",
  too_many_pixels: "Kích thước ảnh quá lớn; hãy giảm độ phân giải.",
  animated_image: "Vui lòng chọn ảnh tĩnh.",
  invalid_image: "Tệp không phải ảnh PNG, JPEG hoặc WebP hợp lệ.",
};

function showResult(result) {
  el("status").textContent = result.status_label;
  el("explanation").textContent = explanations[result.reason] || "";
  el("payload").hidden = result.payload === null;
  el("payload").textContent = result.payload ?? "";
  el("score").hidden = result.risk_score === null;
  el("score").textContent = result.risk_score === null
    ? ""
    : `Điểm nguy cơ: ${result.risk_score.toFixed(3)}; ngưỡng: ${result.threshold.toFixed(3)}`;
  el("result").hidden = false;
}

async function scan(blob, name) {
  request?.abort();
  el("result").hidden = true;
  if (blob.size > 5 * 1024 * 1024) {
    notice.textContent = errors.image_too_large;
    return;
  }
  const current = new AbortController();
  request = current;
  const timeout = setTimeout(() => current.abort(), 10000);
  const body = new FormData();
  body.append("file", blob, name);
  notice.textContent = "Đang đọc ảnh…";
  try {
    const response = await fetch("/predict", {method: "POST", body, signal: current.signal});
    const result = await response.json();
    if (request !== current) return;
    if (!response.ok) {
      notice.textContent = errors[result.detail] || "Không xử lý được ảnh. Hãy thử lại.";
      return;
    }
    showResult(result);
    notice.textContent = "Đã xử lý ảnh.";
  } catch (error) {
    if (request === current) {
      notice.textContent = error.name === "AbortError" ? "Đã hủy đọc ảnh hoặc hết thời gian chờ."
        : "Không kết nối được dịch vụ.";
    }
  } finally {
    clearTimeout(timeout);
    if (request === current) request = null;
  }
}

function stopCamera() {
  cameraRequest += 1;
  for (const track of stream?.getTracks() ?? []) track.stop();
  stream = null;
  video.srcObject = null;
  video.hidden = true;
  el("start").disabled = false;
  el("capture").hidden = true;
  el("stop").hidden = true;
}

async function startCamera() {
  if (!navigator.mediaDevices?.getUserMedia) {
    notice.textContent = "Camera cần HTTPS hoặc localhost. Bạn có thể chọn ảnh.";
    return;
  }
  stopCamera();
  const ticket = cameraRequest;
  el("start").disabled = true;
  el("stop").hidden = false;
  try {
    const selected = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: {facingMode: {ideal: "environment"}, width: {ideal: 1280}},
    });
    if (ticket !== cameraRequest) {
      for (const track of selected.getTracks()) track.stop();
      return;
    }
    stream = selected;
    video.srcObject = selected;
    video.hidden = false;
    await video.play();
    if (ticket !== cameraRequest) return;
    el("capture").hidden = false;
    notice.textContent = "Đưa một mã QR vào khung hình.";
  } catch {
    if (ticket !== cameraRequest) return;
    stopCamera();
    notice.textContent = "Không bật được camera. Kiểm tra quyền hoặc chọn ảnh.";
  }
}

function capture() {
  if (!stream || !video.videoWidth) return;
  const canvas = document.createElement("canvas");
  const scale = Math.min(1, 1440 / Math.max(video.videoWidth, video.videoHeight));
  canvas.width = Math.round(video.videoWidth * scale);
  canvas.height = Math.round(video.videoHeight * scale);
  canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
  stopCamera();
  canvas.toBlob((frame) => {
    if (frame) scan(frame, "camera.jpg");
    else notice.textContent = "Không chụp được ảnh từ camera.";
  }, "image/jpeg", 0.86);
}

image.addEventListener("change", () => {
  const file = image.files[0];
  if (!file) return;
  stopCamera();
  scan(file, file.name);
  image.value = "";
});
el("start").addEventListener("click", startCamera);
el("stop").addEventListener("click", stopCamera);
el("capture").addEventListener("click", capture);
window.addEventListener("pagehide", () => {
  request?.abort();
  stopCamera();
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden) stopCamera();
});
