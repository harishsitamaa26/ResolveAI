"""Keep test processes and their Streamlit subprocesses off the live exporter."""
import os

os.environ["LANGFUSE_ENABLED"] = "false"
