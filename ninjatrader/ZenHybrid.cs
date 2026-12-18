// ZenFlow Hybrid v1.1 for NinjaTrader 8 (port of the TradingView strategy "ZenFlow Hybrid v1.1").
// Runs on an MNQ 1-minute chart in the Sim101 (simulation) account: 5-minute A+ signals, 1-hour bias,
// retest entries on the 5m chart for longs and the 2m chart for shorts, stop/target brackets,
// session window, per-trade risk cap, session loss limit and trade cap.
//
// Install: NinjaTrader 8 > New > NinjaScript Editor > Strategies (right-click) > New Strategy,
// name it ZenHybrid, replace all the text with this file, press F5 to compile.
// Use: open an MNQ 1 Minute chart, Strategies > ZenHybrid, Account = Sim101, Enabled = true.
// Times are the platform's time zone: set Tools > Options > General > Time zone to Central.
// Research tool, not financial advice. Simulation first.
#region Using declarations
using System;
using System.ComponentModel;
using System.ComponentModel.DataAnnotations;
using NinjaTrader.Cbi;
using NinjaTrader.Data;
using NinjaTrader.NinjaScript;
using NinjaTrader.NinjaScript.Indicators;
#endregion

namespace NinjaTrader.NinjaScript.Strategies
{
    public class ZenHybrid : Strategy
    {
        // series indexes
        private const int P = 0, M5 = 1, H1 = 2, M2 = 3;

        private EMA ema9, ema21, h9, h21;
        private ATR atr5, atr2;
        private ADX adx5;
        private SMA vol20;
        private MIN min5;
        private MAX max5;

        // session VWAP (of close, like Pine ta.vwap(close)) on the 5m series
        private double cumPV, cumV, vwap;

        // signal engine state
        private int lastSigBar = -1000;
        private bool prevRaw;

        // setup state
        private int pending;                 // 1 long, -1 short, 0 none
        private DateTime born;
        private double retestLevel, invalidation;
        private bool direct;

        // session controls
        private bool wasInSession;
        private double sessionStartPL;
        private int sessionTrades;

        [NinjaScriptProperty, Display(Name = "Require 1H bias", Order = 1, GroupName = "Zen")]
        public bool UseBias { get; set; }
        [NinjaScriptProperty, Range(0, 100), Display(Name = "Minimum ADX", Order = 2, GroupName = "Zen")]
        public double AdxMin { get; set; }
        [NinjaScriptProperty, Display(Name = "Direct entry ADX", Order = 3, GroupName = "Zen")]
        public double StrongAdx { get; set; }
        [NinjaScriptProperty, Display(Name = "Direct entry relative volume", Order = 4, GroupName = "Zen")]
        public double StrongVol { get; set; }
        [NinjaScriptProperty, Display(Name = "Direct entry body / ATR", Order = 5, GroupName = "Zen")]
        public double Displacement { get; set; }
        [NinjaScriptProperty, Display(Name = "Max breakout extension / ATR", Order = 6, GroupName = "Zen")]
        public double MaxExtension { get; set; }
        [NinjaScriptProperty, Display(Name = "Max planned risk ($)", Order = 7, GroupName = "Risk")]
        public double RiskBudget { get; set; }
        [NinjaScriptProperty, Display(Name = "Session loss limit ($)", Order = 8, GroupName = "Risk")]
        public double DailyLoss { get; set; }
        [NinjaScriptProperty, Display(Name = "Max trades per session", Order = 9, GroupName = "Risk")]
        public int MaxTrades { get; set; }
        [NinjaScriptProperty, Display(Name = "Reward / risk", Order = 10, GroupName = "Risk")]
        public double RR { get; set; }
        [NinjaScriptProperty, Display(Name = "Setup expiry (minutes)", Order = 11, GroupName = "Zen")]
        public int ExpiryMin { get; set; }
        [NinjaScriptProperty, Display(Name = "Retest ATR tolerance", Order = 12, GroupName = "Zen")]
        public double Tolerance { get; set; }
        [NinjaScriptProperty, Display(Name = "Stop ATR buffer", Order = 13, GroupName = "Zen")]
        public double Buffer { get; set; }
        [NinjaScriptProperty, Display(Name = "Session start (HHmm, platform time)", Order = 14, GroupName = "Session")]
        public int SessionStart { get; set; }
        [NinjaScriptProperty, Display(Name = "Session end (HHmm, platform time)", Order = 15, GroupName = "Session")]
        public int SessionEnd { get; set; }

        protected override void OnStateChange()
        {
            if (State == State.SetDefaults)
            {
                Name = "ZenHybrid";
                Description = "ZenFlow Hybrid v1.1: 5m A+ signals, 1h bias, retest entries (5m longs, 2m shorts).";
                Calculate = Calculate.OnBarClose;
                EntriesPerDirection = 1;
                EntryHandling = EntryHandling.AllEntries;
                IsExitOnSessionCloseStrategy = true;
                ExitOnSessionCloseSeconds = 60;
                BarsRequiredToTrade = 30;
                StopTargetHandling = StopTargetHandling.PerEntryExecution;
                UseBias = true; AdxMin = 20; StrongAdx = 25; StrongVol = 1.5; Displacement = 0.6;
                MaxExtension = 1.0; RiskBudget = 100; DailyLoss = 200; MaxTrades = 2; RR = 3.0;
                ExpiryMin = 15; Tolerance = 0.25; Buffer = 0.20; SessionStart = 1700; SessionEnd = 2200;
            }
            else if (State == State.Configure)
            {
                AddDataSeries(BarsPeriodType.Minute, 5);    // M5: signals and long execution
                AddDataSeries(BarsPeriodType.Minute, 60);   // H1: bias
                AddDataSeries(BarsPeriodType.Minute, 2);    // M2: short execution
            }
            else if (State == State.DataLoaded)
            {
                ema9 = EMA(BarsArray[M5], 9); ema21 = EMA(BarsArray[M5], 21);
                h9 = EMA(BarsArray[H1], 9); h21 = EMA(BarsArray[H1], 21);
                atr5 = ATR(BarsArray[M5], 14); atr2 = ATR(BarsArray[M2], 14);
                adx5 = ADX(BarsArray[M5], 14);
                vol20 = SMA(Volumes[M5], 20);
                min5 = MIN(Lows[M5], 5); max5 = MAX(Highs[M5], 5);
            }
        }

        private bool InWindow(DateTime t)
        {
            int hm = t.Hour * 100 + t.Minute;
            return SessionStart <= SessionEnd ? (hm >= SessionStart && hm < SessionEnd)
                                              : (hm >= SessionStart || hm < SessionEnd);
        }

        private double ClosedPL()
        {
            return SystemPerformance.AllTrades.TradesPerformance.Currency.CumProfit;
        }

        private int Bias()
        {
            if (CurrentBars[H1] < 22) return 0;
            double c = Closes[H1][0], f = h9[0], s = h21[0];   // last COMPLETED hour bar
            if (c > s && f > s) return 1;
            if (c < s && f < s) return -1;
            return 0;
        }

        protected override void OnBarUpdate()
        {
            if (CurrentBars[P] < 2 || CurrentBars[M5] < 25 || CurrentBars[M2] < 15) return;

            if (BarsInProgress == M5) { OnFiveMinute(); return; }
            if (BarsInProgress == M2) { if (pending == -1) TryRetest(M2, atr2[0]); return; }
            if (BarsInProgress != P) return;

            // ---- primary 1-minute bar: session bookkeeping, expiry, invalidation, session exit
            bool inSession = InWindow(Time[0]);
            if (inSession && !wasInSession) { sessionStartPL = ClosedPL(); sessionTrades = 0; }
            if (!inSession && wasInSession)
            {
                if (Position.MarketPosition == MarketPosition.Long) ExitLong("Session End", "Long");
                if (Position.MarketPosition == MarketPosition.Short) ExitShort("Session End", "Short");
                pending = 0;
            }
            wasInSession = inSession;

            if (pending != 0)
            {
                if (!inSession || LimitHit() || (Time[0] - born).TotalMinutes > ExpiryMin)
                    pending = 0;
                else if ((pending == 1 && Close[0] < invalidation) || (pending == -1 && Close[0] > invalidation))
                    pending = 0;
            }
            if (pending != 0 && direct) Enter(invalidation);
        }

        private bool LimitHit()
        {
            return (ClosedPL() - sessionStartPL) <= -DailyLoss || sessionTrades >= MaxTrades;
        }

        // ---- 5-minute bar close: VWAP, A+ signal, long retests
        private void OnFiveMinute()
        {
            if (BarsArray[M5].IsFirstBarOfSession) { cumPV = 0; cumV = 0; }
            double v5 = Volumes[M5][0], c5 = Closes[M5][0];
            cumPV += c5 * v5; cumV += v5;
            vwap = cumV > 0 ? cumPV / cumV : c5;

            if (pending == 1) TryRetest(M5, atr5[0]);   // long execution TF = 5m

            double o = Opens[M5][0], h = Highs[M5][0], l = Lows[M5][0], c = c5;
            double a = atr5[0], adx = adx5[0];
            double va = vol20[0], rv = va > 0 ? v5 / va : 0;
            double rng = Math.Max(h - l, TickSize), body = Math.Abs(c - o), loc = (c - l) / rng;
            bool bullReject = Math.Min(o, c) - l >= body * 1.2 && loc >= 0.60 && c > o;
            bool bearReject = h - Math.Max(o, c) >= body * 1.2 && loc <= 0.40 && c < o;
            double hh2 = Math.Max(Highs[M5][1], Highs[M5][2]), ll2 = Math.Min(Lows[M5][1], Lows[M5][2]);
            bool bullTrig = c > hh2 || bullReject, bearTrig = c < ll2 || bearReject;
            double f = ema9[0], s = ema21[0];
            bool bull = c > s && f > s && c > vwap && rv > 1.2 && c > Highs[M5][1] && bullTrig && adx >= AdxMin;
            bool bear = c < s && f < s && c < vwap && rv > 1.2 && c < Lows[M5][1] && bearTrig && adx >= AdxMin;
            bool raw = bull || bear;
            int bi = CurrentBars[M5];
            bool sig = raw && !prevRaw && bi - lastSigBar > 10;
            prevRaw = raw;
            if (!sig) return;
            lastSigBar = bi;

            int d = bull ? 1 : -1;
            double lev = bull ? Highs[M5][1] : Lows[M5][1];
            double lo5 = min5[0], hi5 = max5[0];
            double stop = bull ? lo5 - a * Buffer : hi5 + a * Buffer;
            bool strong = adx >= StrongAdx && rv >= StrongVol && body >= a * Displacement && Math.Abs(c - lev) <= a * MaxExtension;

            pending = 0;
            if (!InWindow(Times[M5][0]) || LimitHit() || Position.MarketPosition != MarketPosition.Flat) return;
            if (UseBias && d != Bias()) { Print($"{Times[M5][0]} bias rejected {(d == 1 ? "long" : "short")}"); return; }
            pending = d; born = Times[M5][0]; retestLevel = lev; invalidation = stop; direct = strong;
            Print($"{born} {(d == 1 ? "LONG" : "SHORT")} setup, level {lev}, stop {stop}, {(strong ? "direct" : "await retest")}");
        }

        // ---- retest on the execution timeframe (5m longs / 2m shorts), after the setup was born
        private void TryRetest(int idx, double ea)
        {
            if (pending == 0 || Times[idx][0] <= born || Position.MarketPosition != MarketPosition.Flat) return;
            double eo = Opens[idx][0], eh = Highs[idx][0], el = Lows[idx][0], ec = Closes[idx][0];
            bool ok = pending == 1 ? (el <= retestLevel + ea * Tolerance && ec > retestLevel && ec > eo)
                                   : (eh >= retestLevel - ea * Tolerance && ec < retestLevel && ec < eo);
            if (!ok) return;
            double cand = direct ? invalidation : (pending == 1 ? el - ea * Buffer : eh + ea * Buffer);
            Enter(cand);
        }

        private void Enter(double stopPrice)
        {
            if (pending == 0 || !InWindow(Time[0]) || LimitHit() || Position.MarketPosition != MarketPosition.Flat) return;
            double stop = Instrument.MasterInstrument.RoundToTickSize(stopPrice);
            double px = Closes[P][0];
            double riskPts = (px - stop) * pending;
            double pv = Instrument.MasterInstrument.PointValue;
            double est = riskPts * pv + 2 * TickSize * pv + 1.50;
            double sessPL = ClosedPL() - sessionStartPL;
            if (riskPts <= 0 || est > RiskBudget || sessPL - est < -DailyLoss)
            {
                if (direct) { direct = false; Print($"{Time[0]} wide stop (${est:F0}), waiting for a retest"); }
                else Print($"{Time[0]} risk rejected (${est:F0})");
                return;
            }
            double target = Instrument.MasterInstrument.RoundToTickSize(px + pending * riskPts * RR);
            string name = pending == 1 ? "Long" : "Short";
            SetStopLoss(name, CalculationMode.Price, stop, false);
            SetProfitTarget(name, CalculationMode.Price, target);
            if (pending == 1) EnterLong(1, name); else EnterShort(1, name);
            sessionTrades++;
            Print($"{Time[0]} {name.ToUpper()} entry ~{px} stop {stop} target {target} planned risk ${est:F2}");
            pending = 0;
        }
    }
}
