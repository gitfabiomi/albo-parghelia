#!/bin/zsh
cd "$HOME/albo-parghelia" || exit 1
source .venv/bin/activate
python src/main.py "$@"

echo ""
echo "✅ Operazione completata. L'app Google Drive sincronizzerà automaticamente eventuali nuovi file."
