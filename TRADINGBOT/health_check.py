#!/usr/bin/env python3
"""
Health check dla AI Consultation System.
Sprawdza czy wszystkie komponenty są gotowe do działania.
"""

import os
import sys
import json
from pathlib import Path
from datetime import datetime, timedelta

# Colors for terminal
GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
BLUE = "\033[94m"
RESET = "\033[0m"

def check_mark(status):
    return f"{GREEN}✓{RESET}" if status else f"{RED}✗{RESET}"

def print_header(text):
    print(f"\n{BLUE}{'=' * 80}{RESET}")
    print(f"{BLUE}{text.center(80)}{RESET}")
    print(f"{BLUE}{'=' * 80}{RESET}\n")

def check_env_file():
    """Sprawdź czy plik .env istnieje i ma wymagane klucze."""
    print("🔑 Checking .env file...")
    
    env_path = Path(r"C:\Users\mm\Documents\secret\.env")
    if not env_path.exists():
        print(f"  {RED}✗{RESET} .env file not found at {env_path}")
        return False
    
    print(f"  {GREEN}✓{RESET} .env file exists")
    
    # Load and check keys
    from dotenv import load_dotenv
    load_dotenv(env_path)
    
    required_keys = ["OPENAI_API_KEY", "BYBIT_API_KEY", "BYBIT_API_SECRET"]
    all_present = True
    
    for key in required_keys:
        value = os.getenv(key)
        if value:
            print(f"  {GREEN}✓{RESET} {key} is set (length: {len(value)})")
        else:
            print(f"  {RED}✗{RESET} {key} is missing!")
            all_present = False
    
    return all_present

def check_screenshots():
    """Sprawdź czy screenshots są aktualne."""
    print("\n📸 Checking screenshots...")
    
    screenshots_dir = Path("screenshots")
    if not screenshots_dir.exists():
        print(f"  {RED}✗{RESET} Screenshots directory not found")
        return False
    
    print(f"  {GREEN}✓{RESET} Screenshots directory exists")
    
    # Check for recent screenshots
    now = datetime.now()
    max_age = timedelta(hours=24)
    
    patterns = ["*_1D_*.png", "*_15m_*.png", "*_5m_*.png"]
    found_recent = False
    
    for pattern in patterns:
        files = list(screenshots_dir.glob(pattern))
        if files:
            latest = max(files, key=lambda p: p.stat().st_mtime)
            age = now - datetime.fromtimestamp(latest.stat().st_mtime)
            
            if age < max_age:
                print(f"  {GREEN}✓{RESET} {pattern}: {latest.name} ({age.seconds // 3600}h old)")
                found_recent = True
            else:
                print(f"  {YELLOW}⚠{RESET}  {pattern}: {latest.name} ({age.days}d old - may be stale)")
        else:
            print(f"  {YELLOW}⚠{RESET}  No files matching {pattern}")
    
    return found_recent

def check_strategic_cache():
    """Sprawdź strategic briefs."""
    print("\n🧠 Checking strategic cache...")
    
    cache_dir = Path("strategic_cache")
    if not cache_dir.exists():
        print(f"  {RED}✗{RESET} Strategic cache directory not found")
        return False
    
    print(f"  {GREEN}✓{RESET} Strategic cache directory exists")
    
    # Check for recent briefs
    now = datetime.now()
    max_age = timedelta(hours=24)

    # Prefer configured symbol list from webhook; fallback to BTC only.
    symbols = ["BTC/USDT"]
    try:
        sys.path.insert(0, str(Path(__file__).parent))
        import tv_webhook

        raw = getattr(tv_webhook, "SUPPORTED_SYMBOLS", None)
        if isinstance(raw, (list, tuple, set)) and raw:
            # tv_webhook symbols look like: BTC/USDT, ETH/USDT, ...
            symbols = list(raw)
    except Exception:
        pass

    all_present = True
    for sym in symbols:
        sym_key = str(sym).replace("/", "")
        briefs = [f"{sym_key}_daily_brief.json", f"{sym_key}_tactical_brief.json"]

        for brief in briefs:
            brief_path = cache_dir / brief
            if brief_path.exists():
                age = now - datetime.fromtimestamp(brief_path.stat().st_mtime)

                # Check if valid JSON
                try:
                    with open(brief_path) as f:
                        json.load(f)

                    if age < max_age:
                        print(f"  {GREEN}✓{RESET} {brief} ({age.seconds // 3600}h old)")
                    else:
                        print(f"  {YELLOW}⚠{RESET}  {brief} ({age.days}d old - may be stale)")
                except Exception as e:
                    print(f"  {RED}✗{RESET} {brief} is invalid: {e}")
                    all_present = False
            else:
                print(f"  {RED}✗{RESET} {brief} not found")
                all_present = False

    return all_present

def check_data_cache():
    """Sprawdź czy są dane świec."""
    print("\n📊 Checking data cache...")
    
    cache_dir = Path("data_cache")
    if not cache_dir.exists():
        print(f"  {RED}✗{RESET} Data cache directory not found")
        return False
    
    print(f"  {GREEN}✓{RESET} Data cache directory exists")
    
    # Check for key symbols and timeframes
    required_files = [
        "BTCUSDT_1m.json",
        "BTCUSDT_5m.json",
        "BTCUSDT_15m.json",
    ]
    
    all_present = True
    for filename in required_files:
        filepath = cache_dir / filename
        if filepath.exists():
            size_kb = filepath.stat().st_size / 1024
            print(f"  {GREEN}✓{RESET} {filename} ({size_kb:.1f} KB)")
        else:
            print(f"  {RED}✗{RESET} {filename} not found")
            all_present = False
    
    return all_present

def check_python_modules():
    """Sprawdź czy wymagane moduły są zainstalowane."""
    print("\n🐍 Checking Python modules...")
    
    required = [
        "openai",
        "flask",
        "ccxt",
        "dotenv",
        "requests",
    ]
    
    all_present = True
    for module in required:
        try:
            __import__(module)
            print(f"  {GREEN}✓{RESET} {module}")
        except ImportError:
            print(f"  {RED}✗{RESET} {module} (install with: pip install {module})")
            all_present = False
    
    return all_present

def check_core_files():
    """Sprawdź czy kluczowe pliki istnieją."""
    print("\n📁 Checking core files...")
    
    required_files = [
        "tv_webhook.py",
        "ai_call_tactical.py",
        "ai_brain_tactical.py",
        "trade_planner.py",
        "tactical_executor.py",
        "strategic_analyst.py",
        "bybit_trade_executor.py",
        "position_monitor.py",
    ]
    
    all_present = True
    for filename in required_files:
        filepath = Path(filename)
        if filepath.exists():
            size_kb = filepath.stat().st_size / 1024
            print(f"  {GREEN}✓{RESET} {filename} ({size_kb:.1f} KB)")
        else:
            print(f"  {RED}✗{RESET} {filename} not found!")
            all_present = False
    
    return all_present

def check_webhook_config():
    """Sprawdź konfigurację webhook."""
    print("\n⚙️  Checking webhook configuration...")
    
    try:
        # Import and check settings
        sys.path.insert(0, str(Path(__file__).parent))
        import tv_webhook
        
        print(f"  Live Trading: {'ENABLED' if tv_webhook.ENABLE_LIVE_TRADING else 'DISABLED (dry-run)'}")
        
        if tv_webhook.ENABLE_LIVE_TRADING:
            print(f"  {YELLOW}⚠{RESET}  Live trading is ENABLED - real money at risk!")
        else:
            print(f"  {GREEN}✓{RESET} Safe mode (dry-run)")
        
        print(f"  Supported symbols: {', '.join(tv_webhook.SUPPORTED_SYMBOLS)}")
        
        return True
    except Exception as e:
        print(f"  {RED}✗{RESET} Failed to load webhook config: {e}")
        return False

def main():
    print_header("🏥 AI CONSULTATION SYSTEM - HEALTH CHECK")
    
    checks = [
        ("Environment Variables", check_env_file),
        ("Python Modules", check_python_modules),
        ("Core Files", check_core_files),
        ("Screenshots", check_screenshots),
        ("Strategic Cache", check_strategic_cache),
        ("Data Cache", check_data_cache),
        ("Webhook Config", check_webhook_config),
    ]
    
    results = {}
    for name, check_func in checks:
        try:
            results[name] = check_func()
        except Exception as e:
            print(f"\n{RED}✗{RESET} {name} check failed with error: {e}")
            results[name] = False
    
    # Summary
    print_header("📋 SUMMARY")
    
    all_passed = all(results.values())
    
    for name, passed in results.items():
        status = f"{GREEN}PASS{RESET}" if passed else f"{RED}FAIL{RESET}"
        print(f"  {name.ljust(30)} [{status}]")
    
    print("\n" + "=" * 80)
    
    if all_passed:
        print(f"{GREEN}✅ ALL CHECKS PASSED - System ready!{RESET}")
        print("\n🚀 Next steps:")
        print("  1. Start webhook: python tv_webhook.py")
        print("  2. Test flow: python test_ai_consultation_flow.py")
        print("  3. Simulate alert: python simulate_webhook_vision.py")
        return 0
    else:
        print(f"{RED}❌ SOME CHECKS FAILED - Fix issues before proceeding{RESET}")
        print("\n🔧 Recommendations:")
        
        if not results.get("Environment Variables"):
            print("  • Create .env file with API keys")
        if not results.get("Screenshots"):
            print("  • Generate screenshots: python manual_test_vision.py")
        if not results.get("Strategic Cache"):
            print("  • Generate briefs: python strategic_analyst.py")
        if not results.get("Python Modules"):
            print("  • Install requirements: pip install -r requirements.txt")
        
        return 1

if __name__ == "__main__":
    sys.exit(main())
