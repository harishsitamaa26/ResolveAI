
import sys
from dotenv import load_dotenv

load_dotenv()


def main():
    print("=" * 50)
    print("Welcome to ResolveAI")
    print("Intelligent Customer Support Agent")
    print("=" * 50)

    print(f"Python Version: {sys.version.split()[0]}")

    import langchain
    import langgraph
    import streamlit
    import langfuse
    import sqlite3
    import pydantic

    print("\nLangChain: Ready")
    print("LangGraph: Ready")
    print("Streamlit: Ready")
    print("Langfuse: Ready")
    print("SQLite: Ready")
    print("Pydantic: Ready")

    print("\nEnvironment setup completed successfully!")
    print("ResolveAI is ready for development.")


if __name__ == "__main__":
    main()
