# 1. Built-in Python library
import hashlib

# 2. Installed libraries (from requirements.txt)
import pandas as pd
import streamlit as st
from fpdf import FPDF
from supabase import create_client

# 3. Page settings
st.set_page_config(page_title="Evidence Custody", layout="wide")
MAX_MB = 50


# 4. Helper functions
def get_client():
    """Each visitor gets their own connection, so logins never mix."""
    if "client" not in st.session_state:
        st.session_state.client = create_client(
            st.secrets["SUPABASE_URL"], st.secrets["SUPABASE_KEY"]
        )
    return st.session_state.client


def make_hash(uploaded_file):
    """Create the SHA-256 hash of a file."""
    return hashlib.sha256(uploaded_file.getvalue()).hexdigest()


def show_error(error):
    """Show a short message instead of a long error page."""
    st.error(getattr(error, "message", None) or str(error))


def finish(message):
    """Refresh the page and show a success message."""
    st.session_state.message = message
    st.rerun()


def make_pdf(item, custodian, history):
    """Create the PDF custody report for one evidence item."""

    def clean(text):
        return str(text).encode("latin-1", "replace").decode("latin-1")

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Times", "B", 16)
    pdf.cell(0, 10, "Chain of Custody Report", new_x="LMARGIN", new_y="NEXT")

    pdf.set_font("Times", size=12)
    lines = [
        f"Evidence ID: {item['label']}",
        f"Case reference: {item['case_ref']}",
        f"Title: {item['title']}",
        f"File: {item['file_name']} ({item['file_size']} bytes)",
        f"SHA-256: {item['sha256']}",
        f"Current custodian: {custodian}",
    ]
    for line in lines:
        pdf.multi_cell(0, 7, clean(line), new_x="LMARGIN", new_y="NEXT")

    pdf.ln(4)
    pdf.set_font("Times", "B", 14)
    pdf.cell(0, 10, "Custody history (UTC time)", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Times", size=12)
    for row in history:
        text = (
            f"{row['created_at'][:19].replace('T', ' ')} - {row['action']} "
            f"by {row['actor_name']}. {row['details']}"
        )
        pdf.multi_cell(0, 7, clean(text), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1)
    return bytes(pdf.output())


client = get_client()
st.title("Digital Evidence Chain of Custody")

if "message" in st.session_state:
    st.success(st.session_state.pop("message"))

# 5. Login and sign up
if "user_id" not in st.session_state:
    login_tab, signup_tab = st.tabs(["Log in", "Sign up"])

    with login_tab.form("login"):
        email = st.text_input("Email")
        password = st.text_input("Password", type="password")
        if st.form_submit_button("Log in"):
            try:
                result = client.auth.sign_in_with_password(
                    {"email": email.strip(), "password": password}
                )
                st.session_state.user_id = result.user.id
            except Exception as error:
                show_error(error)
            else:
                st.rerun()

    with signup_tab.form("signup"):
        new_email = st.text_input("Email")
        new_password = st.text_input("Password (at least 6 characters)", type="password")
        if st.form_submit_button("Create account"):
            try:
                client.auth.sign_up({"email": new_email.strip(), "password": new_password})
                client.auth.sign_out()
            except Exception as error:
                show_error(error)
            else:
                st.success("Account created. Now open the Log in tab.")
    st.stop()

user_id = st.session_state.user_id

if st.sidebar.button("Log out"):
    try:
        client.auth.sign_out()
    except Exception:
        pass
    st.session_state.clear()
    st.rerun()

# 6. Load the data of this organisation only (the database enforces this)
try:
    people = client.table("profiles").select("*").execute().data
    me = next((p for p in people if p["id"] == user_id), None)
    organisation = None
    if me:
        organisation = client.table("organisations").select("*").execute().data[0]
    evidence = (
        client.table("evidence").select("*").order("evidence_no", desc=True).execute().data
    )
    activity = client.table("activity_log").select("*").order("id", desc=True).execute().data
except Exception as error:
    show_error(error)
    st.info("If your login has expired, log out and log in again.")
    st.stop()

# 7. First login: create or join an organisation
if me is None:
    st.subheader("Set up your profile")
    create_tab, join_tab = st.tabs(["Create an organisation", "Join an organisation"])

    with create_tab.form("create"):
        org_name = st.text_input("Organisation name")
        admin_name = st.text_input("Your full name")
        if st.form_submit_button("Create and become administrator"):
            try:
                client.rpc(
                    "create_organisation",
                    {"p_org_name": org_name, "p_full_name": admin_name},
                ).execute()
            except Exception as error:
                show_error(error)
            else:
                finish("Organisation created.")

    with join_tab.form("join"):
        code = st.text_input("Join code from your administrator")
        member_name = st.text_input("Your full name")
        role = st.selectbox("Role", ["investigator", "examiner"])
        if st.form_submit_button("Join"):
            try:
                client.rpc(
                    "join_organisation",
                    {"p_code": code, "p_full_name": member_name, "p_role": role},
                ).execute()
            except Exception as error:
                show_error(error)
            else:
                finish("You joined the organisation.")
    st.stop()

# 8. Sidebar
st.sidebar.write(f"**{me['full_name']}**")
st.sidebar.write(f"Role: {me['role']}")
st.sidebar.write(f"Organisation: {organisation['name']}")
if me["role"] == "administrator":
    st.sidebar.write("Join code for new users:")
    st.sidebar.code(organisation["join_code"])

names = {p["id"]: p["full_name"] for p in people}
for item in evidence:
    item["label"] = f"EV-{item['evidence_no']:04d}"
items = {f"{e['label']} - {e['title']}": e for e in evidence}

list_tab, register_tab, transfer_tab, verify_tab, history_tab = st.tabs(
    ["Evidence", "Register", "Transfer", "Verify", "History and report"]
)

# 9. Evidence list
with list_tab:
    if evidence:
        table = pd.DataFrame(
            {
                "Evidence ID": e["label"],
                "Case": e["case_ref"],
                "Title": e["title"],
                "File": e["file_name"],
                "Custodian": names.get(e["custodian_id"], "Unknown"),
                "SHA-256": e["sha256"],
            }
            for e in evidence
        )
        st.dataframe(table, hide_index=True)
    else:
        st.info("No evidence registered yet.")

# 10. Register evidence
with register_tab:
    if me["role"] != "investigator":
        st.info("Only investigators can register evidence.")
    else:
        with st.form("register", clear_on_submit=True):
            case_ref = st.text_input("Case reference")
            title = st.text_input("Evidence title")
            file = st.file_uploader("Evidence file", max_upload_size=MAX_MB)
            if st.form_submit_button("Register evidence"):
                if not (case_ref.strip() and title.strip() and file):
                    st.error("Fill in both boxes and choose a file.")
                else:
                    try:
                        client.rpc(
                            "register_evidence",
                            {
                                "p_case_ref": case_ref.strip(),
                                "p_title": title.strip(),
                                "p_file_name": file.name,
                                "p_file_size": file.size,
                                "p_sha256": make_hash(file),
                            },
                        ).execute()
                    except Exception as error:
                        show_error(error)
                    else:
                        finish("Evidence registered.")

# 11. Transfer custody
with transfer_tab:
    mine = {k: e for k, e in items.items() if e["custodian_id"] == user_id}
    receivers = {
        f"{p['full_name']} ({p['role']})": p["id"]
        for p in people
        if p["id"] != user_id and p["role"] != "administrator"
    }
    if not mine:
        st.info("You are not the custodian of any evidence.")
    elif not receivers:
        st.info("No other investigator or examiner has joined yet.")
    else:
        with st.form("transfer"):
            chosen = st.selectbox("Evidence", list(mine))
            receiver = st.selectbox("Transfer to", list(receivers))
            reason = st.text_input("Reason")
            if st.form_submit_button("Transfer custody"):
                try:
                    client.rpc(
                        "transfer_evidence",
                        {
                            "p_evidence": mine[chosen]["id"],
                            "p_to": receivers[receiver],
                            "p_reason": reason,
                        },
                    ).execute()
                except Exception as error:
                    show_error(error)
                else:
                    finish("Custody transferred.")

# 12. Verify a file against its saved hash
with verify_tab:
    if not items:
        st.info("No evidence registered yet.")
    else:
        with st.form("verify"):
            chosen = st.selectbox("Evidence", list(items))
            file = st.file_uploader("File to check", max_upload_size=MAX_MB)
            if st.form_submit_button("Verify"):
                if not file:
                    st.error("Choose a file first.")
                else:
                    try:
                        matched = client.rpc(
                            "verify_evidence",
                            {"p_evidence": items[chosen]["id"], "p_sha256": make_hash(file)},
                        ).execute().data
                    except Exception as error:
                        show_error(error)
                    else:
                        st.write("Saved hash:")
                        st.code(items[chosen]["sha256"])
                        st.write("Hash of this file:")
                        st.code(make_hash(file))
                        if matched:
                            st.success("Match: the file has not been changed.")
                        else:
                            st.error("No match: this file is different from the original.")

# 13. Custody history and PDF report
with history_tab:
    if items:
        chosen = st.selectbox("Evidence", list(items), key="history_item")
        item = items[chosen]
        history = [a for a in reversed(activity) if a["evidence_id"] == item["id"]]
        st.dataframe(
            pd.DataFrame(history, columns=["created_at", "action", "actor_name", "details"]),
            hide_index=True,
        )
        st.download_button(
            "Download PDF custody report",
            make_pdf(item, names.get(item["custodian_id"], "Unknown"), history),
            file_name=f"{item['label']}-custody-report.pdf",
            mime="application/pdf",
        )
    st.subheader("All activity in your organisation")
    st.dataframe(
        pd.DataFrame(activity, columns=["created_at", "action", "actor_name", "details"]),
        hide_index=True,
    )
