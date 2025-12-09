"""
Analiza wzorców zyskownych vs stratnych transakcji
"""

# Dane z ostatniego 7-dniowego testu
trades_data = [
    (1, "SHORT", 86323.82, "trailing_stop", 86246.63, 0.09, 0.65, 9),
    (2, "SHORT", 86026.62, "trailing_stop", 84498.18, 1.78, 0.65, 2),
    (3, "SHORT", 84627.85, "sl_hit", 84950.00, -0.38, 0.65, 1),
    (4, "SHORT", 84991.20, "sl_hit", 85293.30, -0.36, 0.65, 5),
    (5, "LONG", 86562.50, "sl_hit", 86417.80, -0.17, 0.65, 1),
    (6, "LONG", 86433.18, "sl_hit", 86290.40, -0.17, 0.65, 4),
    (7, "LONG", 86624.43, "sl_hit", 86489.13, -0.16, 0.65, 2),
    (8, "LONG", 86603.18, "atr_exit", 87050.80, 0.52, 0.65, 1),
    (9, "LONG", 87066.65, "sl_hit", 86882.62, -0.21, 0.75, 1),
    (10, "LONG", 86955.65, "sl_hit", 86904.80, -0.06, 0.65, 1),
    (11, "LONG", 87009.43, "sl_hit", 86879.90, -0.15, 0.65, 1),
    (12, "LONG", 86981.88, "sl_hit", 86939.69, -0.05, 0.65, 1),
    (13, "SHORT", 86453.90, "sl_hit", 86737.63, -0.33, 0.75, 1),
    (14, "LONG", 87218.15, "trailing_stop", 89970.67, 3.16, 0.75, 16),
    (15, "LONG", 90693.57, "atr_exit", 91706.30, 1.12, 0.65, 1),
    (16, "LONG", 91713.35, "sl_hit", 91054.55, -0.72, 0.90, 9),
    (17, "LONG", 91292.20, "atr_exit", 91794.10, 0.55, 0.75, 2),
    (18, "LONG", 91530.50, "trailing_stop", 92182.87, 0.71, 0.75, 4),
    (19, "LONG", 92734.58, "atr_exit", 93301.30, 0.61, 0.65, 2),
    (20, "LONG", 92884.35, "sl_hit", 92757.70, -0.14, 0.65, 6),
    (21, "LONG", 92907.38, "sl_hit", 92791.30, -0.12, 0.65, 1),
    (22, "LONG", 92850.68, "sl_hit", 92755.50, -0.10, 0.65, 4),
    (23, "SHORT", 92250.45, "sl_hit", 92753.32, -0.55, 0.75, 1),
    (24, "LONG", 93180.38, "sl_hit", 92675.63, -0.54, 0.75, 2),
    (25, "LONG", 93133.03, "atr_exit", 93643.50, 0.55, 0.65, 2),
    (26, "LONG", 93752.43, "sl_hit", 93486.41, -0.28, 0.65, 2),
    (27, "SHORT", 93163.43, "sl_hit", 93524.87, -0.39, 0.75, 3),
    (28, "LONG", 93377.12, "atr_exit", 93892.90, 0.55, 0.65, 2),
    (29, "SHORT", 92715.38, "trailing_stop", 92764.06, -0.05, 0.65, 8),
    (30, "LONG", 92783.57, "sl_hit", 92385.00, -0.43, 0.65, 4),
    (31, "SHORT", 92281.73, "atr_exit", 91245.30, 1.12, 0.75, 7),
    (32, "SHORT", 91208.65, "trailing_stop", 91063.62, 0.16, 0.75, 22),
    (33, "SHORT", 90666.92, "trailing_stop", 88958.18, 1.88, 0.65, 2),
    (34, "SHORT", 89216.00, "sl_hit", 89455.40, -0.27, 0.65, 2),
    (35, "SHORT", 89369.73, "atr_exit", 88899.30, 0.53, 0.65, 5),
    (36, "SHORT", 89042.15, "sl_hit", 89185.00, -0.16, 0.65, 1),
    (37, "SHORT", 89084.95, "sl_hit", 89207.10, -0.14, 0.65, 1),
    (38, "SHORT", 89148.30, "sl_hit", 89273.80, -0.14, 0.65, 1),
    (39, "SHORT", 89284.23, "sl_hit", 89386.40, -0.11, 0.65, 5),
    (40, "LONG", 89784.40, "sl_hit", 89676.90, -0.12, 0.65, 3),
    (41, "SHORT", 89409.45, "sl_hit", 89469.90, -0.07, 0.65, 3),
    (42, "LONG", 89393.90, "sl_hit", 89187.83, -0.23, 0.75, 27),
    (43, "SHORT", 89094.20, "sl_hit", 89213.18, -0.13, 0.75, 1),
    (44, "SHORT", 89188.48, "sl_hit", 89226.10, -0.04, 0.65, 3),
    (45, "LONG", 89388.70, "sl_hit", 89225.81, -0.18, 0.65, 1),
    (46, "SHORT", 88903.83, "trailing_stop", 89064.22, -0.18, 0.65, 5),
    (47, "LONG", 89228.43, "trailing_stop", 90049.21, 0.92, 0.75, 5),
]

wins = []
losses = []

for trade in trades_data:
    num, direction, entry, exit_type, exit_price, pnl, confidence, bars = trade
    
    trade_dict = {
        'num': num,
        'direction': direction,
        'entry': entry,
        'exit_type': exit_type,
        'exit_price': exit_price,
        'pnl': pnl,
        'confidence': confidence,
        'bars': bars
    }
    
    if pnl > 0:
        wins.append(trade_dict)
    else:
        losses.append(trade_dict)

print('='*70)
print('ANALIZA ZYSKOWNYCH VS STRATNYCH TRANSAKCJI (7 DNI)')
print('='*70)

# Statystyki ogólne
print(f'\n📊 STATYSTYKI OGÓLNE:')
print(f'Zyskowne: {len(wins)} ({len(wins)/(len(wins)+len(losses))*100:.1f}%)')
print(f'Stratne: {len(losses)} ({len(losses)/(len(wins)+len(losses))*100:.1f}%)')

# Analiza zyskownych
print(f'\n✅ ZYSKOWNE TRANSAKCJE ({len(wins)}):')
print(f'   Średni zysk: {sum(t["pnl"] for t in wins)/len(wins):.2f}%')
print(f'   Najlepszy: {max(wins, key=lambda x: x["pnl"])["pnl"]}%')

# Exit types dla wins
win_exits = {}
for t in wins:
    exit_type = t['exit_type']
    win_exits[exit_type] = win_exits.get(exit_type, 0) + 1

print(f'\n   Exit Types (Wins):')
for exit_type, count in sorted(win_exits.items(), key=lambda x: -x[1]):
    print(f'     - {exit_type}: {count} ({count/len(wins)*100:.1f}%)')

# Kierunki dla wins
win_directions = {}
for t in wins:
    direction = t['direction']
    win_directions[direction] = win_directions.get(direction, 0) + 1

print(f'\n   Kierunki (Wins):')
for direction, count in sorted(win_directions.items()):
    print(f'     - {direction}: {count} ({count/len(wins)*100:.1f}%)')

# Confidence dla wins
win_confidences = {}
for t in wins:
    conf = t['confidence']
    win_confidences[conf] = win_confidences.get(conf, 0) + 1

print(f'\n   Confidence Level (Wins):')
for conf, count in sorted(win_confidences.items()):
    print(f'     - {conf}: {count} ({count/len(wins)*100:.1f}%)')

# Średnia długość dla wins
avg_bars_wins = sum(t['bars'] for t in wins) / len(wins)
print(f'\n   Średnia długość: {avg_bars_wins:.1f} bars')

# Analiza stratnych
print(f'\n❌ STRATNE TRANSAKCJE ({len(losses)}):')
print(f'   Średnia strata: {sum(t["pnl"] for t in losses)/len(losses):.2f}%')
print(f'   Najgorsza: {min(losses, key=lambda x: x["pnl"])["pnl"]}%')

# Exit types dla losses
loss_exits = {}
for t in losses:
    exit_type = t['exit_type']
    loss_exits[exit_type] = loss_exits.get(exit_type, 0) + 1

print(f'\n   Exit Types (Losses):')
for exit_type, count in sorted(loss_exits.items(), key=lambda x: -x[1]):
    print(f'     - {exit_type}: {count} ({count/len(losses)*100:.1f}%)')

# Kierunki dla losses
loss_directions = {}
for t in losses:
    direction = t['direction']
    loss_directions[direction] = loss_directions.get(direction, 0) + 1

print(f'\n   Kierunki (Losses):')
for direction, count in sorted(loss_directions.items()):
    print(f'     - {direction}: {count} ({count/len(losses)*100:.1f}%)')

# Confidence dla losses
loss_confidences = {}
for t in losses:
    conf = t['confidence']
    loss_confidences[conf] = loss_confidences.get(conf, 0) + 1

print(f'\n   Confidence Level (Losses):')
for conf, count in sorted(loss_confidences.items()):
    print(f'     - {conf}: {count} ({count/len(losses)*100:.1f}%)')

# Średnia długość dla losses
avg_bars_losses = sum(t['bars'] for t in losses) / len(losses)
print(f'\n   Średnia długość: {avg_bars_losses:.1f} bars')

# Small losses
small_losses = [t for t in losses if abs(t["pnl"]) <= 0.20]
print(f'\n   Małe straty (0-0.20%): {len(small_losses)} ({len(small_losses)/len(losses)*100:.1f}%)')
print(f'   Te transakcje: {[t["num"] for t in small_losses]}')

# Very quick losses (1 bar)
quick_losses = [t for t in losses if t['bars'] == 1]
print(f'\n   Bardzo szybkie straty (1 bar): {len(quick_losses)} ({len(quick_losses)/len(losses)*100:.1f}%)')

# Analiza confidence
print(f'\n🎯 PORÓWNANIE CONFIDENCE:')
wins_065 = [t for t in wins if t['confidence'] == 0.65]
wins_075 = [t for t in wins if t['confidence'] == 0.75]
wins_090 = [t for t in wins if t['confidence'] == 0.90]

losses_065 = [t for t in losses if t['confidence'] == 0.65]
losses_075 = [t for t in losses if t['confidence'] == 0.75]
losses_090 = [t for t in losses if t['confidence'] == 0.90]

print(f'\nConfidence 0.65:')
total_065 = len(wins_065) + len(losses_065)
print(f'  Wins: {len(wins_065)} ({len(wins_065)/total_065*100:.1f}%)')
print(f'  Losses: {len(losses_065)} ({len(losses_065)/total_065*100:.1f}%)')

print(f'\nConfidence 0.75:')
total_075 = len(wins_075) + len(losses_075)
print(f'  Wins: {len(wins_075)} ({len(wins_075)/total_075*100:.1f}%)')
print(f'  Losses: {len(losses_075)} ({len(losses_075)/total_075*100:.1f}%)')

if wins_090 or losses_090:
    print(f'\nConfidence 0.90:')
    total_090 = len(wins_090) + len(losses_090)
    print(f'  Wins: {len(wins_090)} ({len(wins_090)/total_090*100:.1f}%)')
    print(f'  Losses: {len(losses_090)} ({len(losses_090)/total_090*100:.1f}%)')

# Seria stratnych
print(f'\n📉 SERIE STRATNYCH:')
all_trades = sorted(wins + losses, key=lambda x: x['num'])
current_streak = []
max_streak = []

for t in all_trades:
    if t['pnl'] < 0:
        current_streak.append(t['num'])
    else:
        if len(current_streak) > len(max_streak):
            max_streak = current_streak.copy()
        current_streak = []

if len(current_streak) > len(max_streak):
    max_streak = current_streak.copy()

if len(max_streak) > 3:
    print(f'   Najdłuższa seria strat: {len(max_streak)} transakcji')
    print(f'   Numery transakcji: {max_streak}')

# Kluczowe wnioski
print(f'\n💡 KLUCZOWE WNIOSKI:')
print(f'\n1. CONFIDENCE NIE FILTRUJE DOBRZE:')
print(f'   - 0.65: {len(losses_065)/(len(wins_065)+len(losses_065))*100:.1f}% strat')
print(f'   - 0.75: {len(losses_075)/(len(wins_075)+len(losses_075))*100:.1f}% strat')
print(f'   → Potrzebujemy lepszego filtra niż sama confidence!')

print(f'\n2. MAŁE STRATY DOMINUJĄ:')
print(f'   - {len(small_losses)} transakcji ze stratą 0-0.20%')
print(f'   → Sugeruje słabe breakouty lub za wczesne wejście')

print(f'\n3. BARDZO SZYBKIE PORAŻKI:')
print(f'   - {len(quick_losses)} transakcji zakończonych po 1 barze (15min)')
print(f'   → Fałszywe breakouty, brak momentum')

print(f'\n4. EXIT TYPES JASNO POKAZUJĄ:')
print(f'   - Wins głównie przez trailing_stop/atr_exit')
print(f'   - Losses głównie przez sl_hit')
print(f'   → Stratne transakcje nigdy nie rozwijają momentum')

print(f'\n📋 PROPONOWANE ROZWIĄZANIA:')
print(f'\n1. VOLUME FILTER:')
print(f'   - Wymagaj objętości > średnia(20) * 1.5')
print(f'   - Prawdziwe breakouty mają większy volume')

print(f'\n2. MOMENTUM CONFIRMATION:')
print(f'   - Poczekaj 1 dodatkową świecę po breakoucie')
print(f'   - Wejdź tylko jeśli momentum się potwierdza')

print(f'\n3. ATR FILTER:')
print(f'   - Wchodź tylko gdy ATR > EMA(ATR, 20)')
print(f'   - Unikaj okresów niskiej zmienności')

print(f'\n4. HIGHER CONFIDENCE ONLY:')
print(f'   - Handluj tylko transakcje >= 0.75 confidence')
print(f'   - Odrzuć wszystkie 0.65 (są prawie losowe)')

print(f'\n5. PRICE ACTION CONFIRMATION:')
print(f'   - Dla LONG: następna świeca musi zamknąć się wyżej')
print(f'   - Dla SHORT: następna świeca musi zamknąć się niżej')
