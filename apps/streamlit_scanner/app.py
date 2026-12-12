import os

import httpx
import streamlit as st


def api(method, path, **kwargs):
    port = int(os.environ.get("QUISHING_API_PORT", "8000"))
    token = st.session_state.get("token")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10, trust_env=False) as client:
        return client.request(method, path, headers=headers, **kwargs)


def sign_in():
    st.title("Quishing QR Scanner")
    with st.form("login", clear_on_submit=True):
        username = st.text_input("Tên đăng nhập", max_chars=80)
        password = st.text_input("Mật khẩu", type="password", max_chars=200)
        if st.form_submit_button("Đăng nhập"):
            result = api("POST", "/auth/login", json={"username": username, "password": password})
            if result.is_success:
                st.session_state["token"] = result.json()["access_token"]
                st.rerun()
            if result.status_code == 429:
                st.warning("Vui lòng thử đăng nhập lại sau một phút.")
            else:
                st.error("Tên đăng nhập hoặc mật khẩu không đúng.")


def scan():
    st.subheader("Đọc mã QR")
    st.caption("Phân tích tĩnh; ứng dụng không mở liên kết trong mã.")
    with st.form("scan"):
        uploaded = st.file_uploader("Ảnh mã QR", type=["png", "jpg", "jpeg", "webp"])
        submitted = st.form_submit_button("Đọc ảnh", type="primary")
    if submitted:
        st.session_state.pop("scan_result", None)
        if not uploaded:
            st.info("Hãy chọn ảnh trước.")
        elif uploaded.size > 5 * 1024 * 1024:
            st.error("Ảnh vượt quá 5 MB.")
        else:
            response = api("POST", "/predict", files={"file": ("scan", uploaded.getvalue())})
            if response.is_success:
                st.session_state["scan_result"] = response.json()
            else:
                st.error("Không đọc được ảnh. Kiểm tra định dạng và kích thước.")
    result = st.session_state.get("scan_result")
    if result:
        st.subheader(result["status_label"])
        if result["risk_score"] is not None:
            st.write(f'Điểm nguy cơ: {result["risk_score"]:.3f}; ngưỡng: {result["threshold"]:.3f}.')
            st.caption("Điểm từ nội dung URL, không xác nhận trang đích an toàn.")
        if result["payload"] is not None:
            st.code(result["payload"], language="text")


def admin_panel():
    with st.expander("Quản trị tài khoản"):
        users = api("GET", "/admin/users")
        if users.is_success:
            st.dataframe(users.json(), hide_index=True)
        with st.form("create_user", clear_on_submit=True):
            username = st.text_input("Tài khoản mới", max_chars=80)
            password = st.text_input("Mật khẩu mới", type="password", max_chars=200)
            role = st.selectbox("Vai trò", ["analyst", "admin"])
            if st.form_submit_button("Tạo tài khoản"):
                response = api("POST", "/admin/users", json={"username": username, "password": password, "role": role})
                if response.is_success:
                    st.rerun()
                st.error("Không tạo được tài khoản. Tên phải duy nhất và mật khẩu phải có ít nhất 12 ký tự.")


def main():
    st.set_page_config(page_title="Quishing QR Scanner", layout="centered")
    try:
        if not st.session_state.get("token"):
            sign_in()
            return
        profile = api("GET", "/auth/me")
        if not profile.is_success:
            st.session_state.clear()
            sign_in()
            return
        user = profile.json()
        st.title("Quishing QR Scanner")
        with st.sidebar:
            st.text(user["username"])
            if st.button("Đăng xuất"):
                api("POST", "/auth/logout")
                st.session_state.clear()
                st.rerun()
        scan()
        st.subheader("Lịch sử gần đây")
        history = api("GET", "/history?limit=50")
        if history.is_success:
            rows = history.json()
            if rows:
                st.dataframe(rows, hide_index=True)
            else:
                st.caption("Chưa có lần quét nào.")
        if user["role"] == "admin":
            admin_panel()
    except (httpx.HTTPError, ValueError):
        st.error("Không kết nối được API cục bộ. Kiểm tra tiến trình và cổng đang chạy.")


if __name__ == "__main__":
    main()
