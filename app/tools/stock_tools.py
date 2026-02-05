"""
Stock Price Retrieval Tools using yfinance API.
Provides real-time and historical stock price data.
"""

from datetime import datetime, timedelta
from typing import Optional
import re
import logging
import yfinance as yf
from langchain_core.tools import tool

# SECURITY (Rule 3): Strict validation pattern for stock symbols.
# Allows 1-5 uppercase letters, covering all major exchanges (NYSE, NASDAQ, etc.)
VALID_SYMBOL_PATTERN = re.compile(r'^[A-Z]{1,5}$')

# SECURITY (Rule 5): Internal logging for debugging without exposing to users
logger = logging.getLogger(__name__)


@tool
def retrieve_realtime_stock_price(symbol: str) -> dict:
    """
    Retrieve the current real-time stock price for a given ticker symbol.
    
    Args:
        symbol: Stock ticker symbol (e.g., 'AMZN' for Amazon, 'AAPL' for Apple)
    
    Returns:
        Dictionary containing current price information including:
        - symbol: The stock ticker
        - current_price: Latest trading price
        - currency: Currency of the price
        - market_state: Whether market is open/closed
        - timestamp: When the data was retrieved
    """
    # SECURITY (Rule 3): Validate and sanitize input before processing
    symbol = symbol.upper().strip()
    if not VALID_SYMBOL_PATTERN.match(symbol):
        return {
            "symbol": symbol,
            "error": "Invalid stock symbol format. Must be 1-5 letters (e.g., AMZN, AAPL).",
            "timestamp": datetime.now().isoformat(),
        }
    
    try:
        ticker = yf.Ticker(symbol)
        info = ticker.info
        
        current_price = info.get("currentPrice") or info.get("regularMarketPrice")
        previous_close = info.get("previousClose") or info.get("regularMarketPreviousClose")
        
        if current_price is None:
            fast_info = ticker.fast_info
            current_price = fast_info.get("lastPrice") or fast_info.get("previousClose")
        
        result = {
            "symbol": symbol.upper(),
            "current_price": current_price,
            "previous_close": previous_close,
            "currency": info.get("currency", "USD"),
            "market_state": info.get("marketState", "UNKNOWN"),
            "day_high": info.get("dayHigh"),
            "day_low": info.get("dayLow"),
            "volume": info.get("volume"),
            "market_cap": info.get("marketCap"),
            "fifty_two_week_high": info.get("fiftyTwoWeekHigh"),
            "fifty_two_week_low": info.get("fiftyTwoWeekLow"),
            "company_name": info.get("longName", info.get("shortName", symbol)),
            "timestamp": datetime.now().isoformat(),
        }
        
        if current_price and previous_close:
            change = current_price - previous_close
            change_percent = (change / previous_close) * 100
            result["price_change"] = round(change, 2)
            result["price_change_percent"] = round(change_percent, 2)
        
        return result
        
    except Exception as e:
        # SECURITY (Rule 5): Log detailed error internally, return generic message
        logger.error(f"Error fetching realtime price for {symbol}: {str(e)}", exc_info=True)
        return {
            "symbol": symbol,
            "error": "Unable to retrieve stock data. Please verify the symbol and try again.",
            "timestamp": datetime.now().isoformat(),
        }


@tool
def retrieve_historical_stock_price(
    symbol: str,
    period: Optional[str] = "3mo",
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    interval: str = "1d"
) -> dict:
    """
    Retrieve historical stock price data for a given ticker symbol.
    
    Args:
        symbol: Stock ticker symbol (e.g., 'AMZN' for Amazon)
        period: Time period for historical data. Valid values: 
                '1d', '5d', '1mo', '3mo', '6mo', '1y', '2y', '5y', '10y', 'ytd', 'max'
                Use this OR start_date/end_date, not both.
        start_date: Start date in 'YYYY-MM-DD' format (optional, use with end_date)
        end_date: End date in 'YYYY-MM-DD' format (optional, use with start_date)
        interval: Data interval. Valid values: '1m', '2m', '5m', '15m', '30m', '60m', '90m', 
                  '1h', '1d', '5d', '1wk', '1mo', '3mo'
    
    Returns:
        Dictionary containing historical price data including:
        - symbol: The stock ticker
        - period/date_range: Time range of data
        - data: List of price records with date, open, high, low, close, volume
        - summary: Statistical summary of the period
    """
    # SECURITY (Rule 3): Validate and sanitize all inputs
    symbol = symbol.upper().strip()
    if not VALID_SYMBOL_PATTERN.match(symbol):
        return {
            "symbol": symbol,
            "error": "Invalid stock symbol format. Must be 1-5 letters (e.g., AMZN, AAPL).",
            "timestamp": datetime.now().isoformat(),
        }
    
    # Validate date formats if provided
    date_pattern = re.compile(r'^\d{4}-\d{2}-\d{2}$')
    if start_date and not date_pattern.match(start_date):
        return {"symbol": symbol, "error": "Invalid start_date format. Use YYYY-MM-DD.", "timestamp": datetime.now().isoformat()}
    if end_date and not date_pattern.match(end_date):
        return {"symbol": symbol, "error": "Invalid end_date format. Use YYYY-MM-DD.", "timestamp": datetime.now().isoformat()}
    
    # Validate period if used
    valid_periods = ['1d', '5d', '1mo', '3mo', '6mo', '1y', '2y', '5y', '10y', 'ytd', 'max']
    if not (start_date and end_date) and period not in valid_periods:
        return {"symbol": symbol, "error": f"Invalid period. Must be one of: {', '.join(valid_periods)}", "timestamp": datetime.now().isoformat()}
    
    # Validate interval
    valid_intervals = ['1m', '2m', '5m', '15m', '30m', '60m', '90m', '1h', '1d', '5d', '1wk', '1mo', '3mo']
    if interval not in valid_intervals:
        return {"symbol": symbol, "error": f"Invalid interval. Must be one of: {', '.join(valid_intervals)}", "timestamp": datetime.now().isoformat()}
    
    try:
        ticker = yf.Ticker(symbol)
        
        if start_date and end_date:
            hist = ticker.history(start=start_date, end=end_date, interval=interval)
        else:
            hist = ticker.history(period=period, interval=interval)
        
        if hist.empty:
            return {
                "symbol": symbol.upper(),
                "error": "No historical data available for the specified period",
                "timestamp": datetime.now().isoformat(),
            }
        
        records = []
        for date, row in hist.iterrows():
            records.append({
                "date": date.strftime("%Y-%m-%d"),
                "open": round(row["Open"], 2),
                "high": round(row["High"], 2),
                "low": round(row["Low"], 2),
                "close": round(row["Close"], 2),
                "volume": int(row["Volume"]),
            })
        
        close_prices = hist["Close"]
        summary = {
            "period_start": records[0]["date"] if records else None,
            "period_end": records[-1]["date"] if records else None,
            "starting_price": records[0]["close"] if records else None,
            "ending_price": records[-1]["close"] if records else None,
            "highest_price": round(close_prices.max(), 2),
            "lowest_price": round(close_prices.min(), 2),
            "average_price": round(close_prices.mean(), 2),
            "total_volume": int(hist["Volume"].sum()),
            "num_trading_days": len(records),
        }
        
        if summary["starting_price"] and summary["ending_price"]:
            change = summary["ending_price"] - summary["starting_price"]
            change_percent = (change / summary["starting_price"]) * 100
            summary["period_change"] = round(change, 2)
            summary["period_change_percent"] = round(change_percent, 2)
        
        result = {
            "symbol": symbol.upper(),
            "interval": interval,
            "data": records,
            "summary": summary,
            "timestamp": datetime.now().isoformat(),
        }
        
        if start_date and end_date:
            result["date_range"] = {"start": start_date, "end": end_date}
        else:
            result["period"] = period
        
        return result
        
    except Exception as e:
        # SECURITY (Rule 5): Log detailed error internally, return generic message
        logger.error(f"Error fetching historical data for {symbol}: {str(e)}", exc_info=True)
        return {
            "symbol": symbol,
            "error": "Unable to retrieve historical data. Please verify the symbol and parameters.",
            "timestamp": datetime.now().isoformat(),
        }
