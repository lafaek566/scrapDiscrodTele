import os
from pathlib import Path
import sys

# ensure project root is on path
sys.path.append(str(Path(__file__).resolve().parents[1]))

from app import app


if __name__ == '__main__':
    host = os.getenv('FLASK_HOST', '127.0.0.1')
    port = int(os.getenv('FLASK_PORT', 5000))
    app.run(host=host, port=port, debug=True)
