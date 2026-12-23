import hashlib
import uuid
from datetime import datetime, timezone

import pandas as pd
import streamlit as st
from fpdf import FPDF
from supabase import create_client

st.set_page_config(page_title="Evidence Custody", layout="wide")

st.title("Digital Evidence Chain of Custody")
st.write("Register, track, transfer and verify digital evidence.")
# 5. Hash check
st.header("Evidence hash check")

original = st.file_uploader("Upload the original file", key="original")
if original:
    original_hash = hashlib.sha256(original.getvalue()).hexdigest()
    st.write("Original SHA-256 hash:")
    st.code(original_hash)

    copy = st.file_uploader("Upload the file to verify", key="copy")
    if copy:
        copy_hash = hashlib.sha256(copy.getvalue()).hexdigest()
        st.write("SHA-256 hash of this file:")
        st.code(copy_hash)

        if copy_hash == original_hash:
            st.success("Match: the file has not been changed.")
        else:
            st.error("No match: this file is different from the original.")
