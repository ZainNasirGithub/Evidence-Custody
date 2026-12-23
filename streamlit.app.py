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
