"""python -m harness [--start-model] [--no-browser] [--log]   啟動服務
python -m harness setup [...]                                 首次設定（安裝程式會調用）
python -m harness hardware                                    印出硬體偵測結果和推薦參數"""
import sys

if len(sys.argv) > 1 and sys.argv[1] == "setup":
    from .firstrun import main as setup_main
    sys.exit(setup_main(sys.argv[2:]))
elif len(sys.argv) > 1 and sys.argv[1] == "hardware":
    from .hardware import main as hw_main
    hw_main(sys.argv[2:])
else:
    from .server import main
    main()
