"""Root launcher for running the Agentic AI Invoice System on Windows."""

from backend.app import create_app
from backend.config import Config

app = create_app()

if __name__ == "__main__":
    app.run(host=Config.HOST, port=Config.PORT, debug=True)
