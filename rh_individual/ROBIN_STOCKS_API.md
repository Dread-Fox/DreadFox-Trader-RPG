# robin_stocks.robinhood function reference (installed v3.4.0)

Generated from the installed package; cross-checked against https://robin-stocks.readthedocs.io/en/latest/robinhood.html

## helper (20)

- `convert_none_to_string(func)` — A decorator for converting a None Type into a blank string
- `error_argument_not_key_in_dictionary(keyword)` — 
- `error_must_be_nonzero(keyword)` — 
- `error_ticker_does_not_exist(ticker)` — 
- `filter_data(data, info)` — Takes the data and extracts the value for the keyword that matches info.
- `get_output()` — Gets the current global output stream
- `id_for_chain(symbol)` — Takes a stock ticker and returns the chain id associated with a stocks option.
- `id_for_group(symbol)` — Takes a stock ticker and returns the id associated with the group.
- `id_for_option(symbol, expirationDate, strike, optionType)` — Returns the id associated with a specific option order.
- `id_for_stock(symbol)` — Takes a stock ticker and returns the instrument id associated with the stock.
- `inputs_to_set(inputSymbols)` — Takes in the parameters passed to *args and puts them in a set and a list.
- `login_required(func)` — A decorator for indicating which methods require the user to be logged
- `request_delete(url)` — For a given url and payload, makes a delete request and returns the response.
- `request_document(url, payload=None)` — Using a document url, makes a get request and returnes the session data.
- `request_get(url, dataType='regular', payload=None, jsonify_data=True)` — For a given url and payload, makes a get request and returns the data.
- `request_post(url, payload=None, timeout=16, json=False, jsonify_data=True)` — For a given url and payload, makes a post request and returns the response. Allows for responses other than 200.
- `round_price(price)` — Takes a price and rounds it to an appropriate decimal place that Robinhood will accept.
- `set_login_state(logged_in)` — Sets the login state
- `set_output(output)` — Sets the global output stream
- `update_session(key, value)` — Updates the session header used by the requests library.

## authentication (3)

- `generate_device_token()` — Generates a cryptographically secure device token.
- `login(username=None, password=None, expiresIn=86400, scope='internal', store_session=True, mfa_code=None, pickle_path='', pickle_name='')` — Handles the login process to Robinhood, including multi-factor authentication, session persistence, and verification handling.
- `logout()` — Logs out from Robinhood by clearing session data.

## profiles (6)

- `load_account_profile(account_number=None, info=None, dataType='indexzero')` — Gets the information associated with the accounts profile,including day
- `load_basic_profile(info=None)` — Gets the information associated with the personal profile,
- `load_investment_profile(info=None)` — Gets the information associated with the investment profile.
- `load_portfolio_profile(account_number=None, info=None)` — Gets the information associated with the portfolios profile,
- `load_security_profile(info=None)` — Gets the information associated with the security profile.
- `load_user_profile(info=None)` — Gets the information associated with the user profile,

## stocks (16)

- `find_instrument_data(query)` — Will search for stocks that contain the query keyword and return the instrument data.
- `get_earnings(symbol, info=None)` — Returns the earnings for the different financial quarters.
- `get_events(symbol, info=None)` — Returns the events related to a stock that the user owns. For example, if you owned options for USO and that stock     underwent a stock split resulting in you owning shares of newly created USO1, then that event will be returned when calling     get_events('uso1')
- `get_fundamentals(inputSymbols, info=None)` — Takes any number of stock tickers and returns fundamental information
- `get_instrument_by_url(url, info=None)` — Takes a single url for the stock. Should be located at ``https://api.robinhood.com/instruments/<id>`` where <id> is the
- `get_instruments_by_symbols(inputSymbols, info=None)` — Takes any number of stock tickers and returns information held by the market
- `get_latest_price(inputSymbols, priceType=None, includeExtendedHours=True)` — Takes any number of stock tickers and returns the latest price of each one as a string.
- `get_news(symbol, info=None)` — Returns news stories for a stock.
- `get_pricebook_by_id(stock_id, info=None)` — Represents Level II Market Data provided for Gold subscribers
- `get_pricebook_by_symbol(symbol, info=None)` — Represents Level II Market Data provided for Gold subscribers
- `get_quotes(inputSymbols, info=None)` — Takes any number of stock tickers and returns information pertaining to its price.
- `get_ratings(symbol, info=None)` — Returns the ratings for a stock, including the number of buy, hold, and sell ratings.
- `get_splits(symbol, info=None)` — Returns the date, divisor, and multiplier for when a stock split occureed.
- `get_stock_historicals(inputSymbols, interval='hour', span='week', bounds='regular', info=None)` — Represents the historicl data for a stock.
- `get_stock_quote_by_id(stock_id, info=None)` — Represents basic stock quote information
- `get_stock_quote_by_symbol(symbol, info=None)` — Represents basic stock quote information

## options (18)

- `find_options_by_expiration(inputSymbols, expirationDate, optionType=None, info=None)` — Returns a list of all the option orders that match the seach parameters
- `find_options_by_expiration_and_strike(inputSymbols, expirationDate, strikePrice, optionType=None, info=None)` — Returns a list of all the option orders that match the seach parameters
- `find_options_by_specific_profitability(inputSymbols, expirationDate=None, strikePrice=None, optionType=None, typeProfit='chance_of_profit_short', profitFloor=0.0, profitCeiling=1.0, info=None)` — Returns a list of option market data for several stock tickers that match a range of profitability.
- `find_options_by_strike(inputSymbols, strikePrice, optionType=None, info=None)` — Returns a list of all the option orders that match the seach parameters
- `find_tradable_options(symbol, expirationDate=None, strikePrice=None, optionType=None, info=None)` — Returns a list of all available options for a stock.
- `get_aggregate_open_positions(info=None, account_number=None)` — Collapses all open option positions for a stock into a single dictionary.
- `get_aggregate_positions(info=None, account_number=None)` — Collapses all option orders for a stock into a single dictionary.
- `get_all_option_positions(info=None, account_number=None)` — Returns all option positions ever held for the account.
- `get_chains(symbol, info=None)` — Returns the chain information of an option.
- `get_market_options(info=None)` — Returns a list of all options.
- `get_open_option_positions(account_number=None, info=None)` — Returns all open option positions for the account.
- `get_option_historicals(symbol, expirationDate, strikePrice, optionType, interval='hour', span='week', bounds='regular', info=None)` — Returns the data that is used to make the graphs.
- `get_option_instrument_data(symbol, expirationDate, strikePrice, optionType, info=None)` — Returns the option instrument data for the stock option.
- `get_option_instrument_data_by_id(id, info=None)` — Returns the option instrument information.
- `get_option_market_data(inputSymbols, expirationDate, strikePrice, optionType, info=None)` — Returns the option market data for the stock option, including the greeks,
- `get_option_market_data_by_id(id, info=None)` — Returns the option market data for a stock, including the greeks,
- `spinning_cursor()` — This is a generator function to yield a character. 
- `write_spinner()` — Function to create a spinning cursor to tell user that the code is working on getting market data. 

## markets (10)

- `get_all_stocks_from_market_tag(tag, info=None)` — Returns all the stock quote information that matches a tag category.
- `get_currency_pairs(info=None)` — Returns currency pairs
- `get_market_hours(market, date, info=None)` — Returns the opening and closing hours of a specific market on a specific date. Also will tell you if market is
- `get_market_next_open_hours(market, info=None)` — Returns the opening and closing hours for the next open trading day after today. Also will tell you if market is
- `get_market_next_open_hours_after_date(market, date, info=None)` — Returns the opening and closing hours for the next open trading day after a date that is specified. Also will tell you if market is
- `get_market_today_hours(market, info=None)` — Returns the opening and closing hours of a specific market for today. Also will tell you if market is
- `get_markets(info=None)` — Returns a list of available markets.
- `get_top_100(info=None)` — Returns a list of the Top 100 stocks on Robin Hood.
- `get_top_movers(info=None)` — Returns a list of the Top 20 movers on Robin Hood.
- `get_top_movers_sp500(direction, info=None)` — Returns a list of the top S&P500 movers up or down for the day.

## account (34)

- `build_holdings(with_dividends=False)` — Builds a dictionary of important information regarding the stocks and positions owned by the user.
- `build_user_profile(account_number=None)` — Builds a dictionary of important information regarding the user account.
- `delete_symbols_from_watchlist(inputSymbols, name='My First List')` — Deletes multiple stock tickers from a watchlist.
- `deposit_funds_to_robinhood_account(ach_relationship, amount, info=None)` — Submits a post request to deposit a certain amount of money from a bank account to Robinhood.
- `download_all_documents(doctype=None, dirpath=None)` — Downloads all the documents associated with an account and saves them as a PDF.
- `download_document(url, name=None, dirpath=None)` — Downloads a document and saves as it as a PDF. If no name is given, document is saved as
- `get_all_positions(info=None)` — Returns a list containing every position ever traded.
- `get_all_watchlists(info=None)` — Returns a list of all watchlists that have been created. Everyone has a 'My First List' watchlist.
- `get_bank_account_info(id, info=None)` — Returns a single dictionary of bank information
- `get_bank_transfers(direction=None, info=None)` — Returns all bank transfers made for the account.
- `get_card_transactions(cardType=None, info=None)` — Returns all debit card transactions made on the account
- `get_day_trades(info=None)` — Returns recent day trades.
- `get_dividends(info=None)` — Returns a list of dividend trasactions that include information such as the percentage rate,
- `get_dividends_by_instrument(instrument, dividend_data)` — Returns a dictionary with three fields when given the instrument value for a stock
- `get_documents(info=None)` — Returns a list of documents that have been released by Robinhood to the account.
- `get_historical_portfolio(interval=None, span='week', bounds='regular', info=None)` — 
- `get_interest_payments(info=None)` — Returns a list of interest payments.
- `get_latest_notification()` — Returns the time of the latest notification.
- `get_linked_bank_accounts(info=None)` — Returns all linked bank accounts.
- `get_margin_calls(symbol=None)` — Returns either all margin calls or margin calls for a specific stock.
- `get_margin_interest(info=None)` — Returns a list of margin interest.
- `get_notifications(info=None)` — Returns a list of notifications.
- `get_open_stock_positions(account_number=None, info=None)` — Returns a list of stocks that are currently held.
- `get_referrals(info=None)` — Returns a list of referrals.
- `get_stock_loan_payments(info=None)` — Returns a list of loan payments.
- `get_subscription_fees(info=None)` — Returns a list of subscription fees.
- `get_total_dividends()` — Returns a float number representing the total amount of dividends paid to the account.
- `get_unified_transfers(info=None)` — Returns all transfers made for the account.
- `get_watchlist_by_name(name='My First List', info=None)` — Returns a list of information related to the stocks in a single watchlist.
- `get_wire_transfers(info=None)` — Returns a list of wire transfers.
- `load_phoenix_account(info=None)` — Returns unified information about your account.
- `post_symbols_to_watchlist(inputSymbols, name='My First List')` — Posts multiple stock tickers to a watchlist.
- `unlink_bank_account(id)` — Unlinks a bank account.
- `withdrawl_funds_to_bank_account(ach_relationship, amount, info=None)` — Submits a post request to withdraw a certain amount of money to a bank account.

## orders (48)

- `cancel_all_crypto_orders()` — Cancels all crypto orders.
- `cancel_all_option_orders(account_number=None)` — Cancels all option orders.
- `cancel_all_stock_orders(account_number=None)` — Cancels all stock orders.
- `cancel_crypto_order(orderID)` — Cancels a specific crypto order.
- `cancel_option_order(orderID)` — Cancels a specific option order.
- `cancel_stock_order(orderID)` — Cancels a specific order.
- `find_stock_orders(**arguments)` — Returns a list of orders that match the keyword parameters.
- `get_all_crypto_orders(info=None)` — Returns a list of all the crypto orders that have been processed for the account.
- `get_all_open_crypto_orders(info=None)` — Returns a list of all the crypto orders that have been processed for the account.
- `get_all_open_option_orders(info=None, account_number=None)` — Returns a list of all the orders that are currently open.
- `get_all_open_stock_orders(info=None, account_number=None)` — Returns a list of all the orders that are currently open.
- `get_all_option_orders(info=None, account_number=None, start_date=None)` — Returns a list of all the option orders that have been processed for the account.
- `get_all_stock_orders(info=None, account_number=None, start_date=None)` — Returns a list of all the orders that have been processed for the account.
- `get_crypto_order_info(order_id)` — Returns the information for a single crypto order.
- `get_option_order_info(order_id)` — Returns the information for a single option order.
- `get_stock_order_info(orderID)` — Returns the information for a single order.
- `order(symbol, quantity, side, limitPrice=None, stopPrice=None, account_number=None, timeInForce='gtc', extendedHours=False, jsonify=True, market_hours='regular_hours')` — A generic order function.
- `order_buy_crypto_by_price(symbol, amountInDollars, timeInForce='gtc', jsonify=True)` — Submits a market order for a crypto by specifying the amount in dollars that you want to trade.
- `order_buy_crypto_by_quantity(symbol, quantity, timeInForce='gtc', jsonify=True)` — Submits a market order for a crypto by specifying the decimal amount of shares to buy.
- `order_buy_crypto_limit(symbol, quantity, limitPrice, timeInForce='gtc', jsonify=True)` — Submits a limit order for a crypto by specifying the decimal amount of shares to buy.
- `order_buy_crypto_limit_by_price(symbol, amountInDollars, limitPrice, timeInForce='gtc', jsonify=True)` — Submits a limit order for a crypto by specifying the decimal price to buy.
- `order_buy_fractional_by_price(symbol, amountInDollars, account_number=None, timeInForce='gfd', extendedHours=False, jsonify=True, market_hours='regular_hours')` — Submits a market order to be executed immediately for fractional shares by specifying the amount in dollars that you want to trade.
- `order_buy_fractional_by_quantity(symbol, quantity, account_number=None, timeInForce='gfd', extendedHours=False, jsonify=True)` — Submits a market order to be executed immediately for fractional shares by specifying the amount that you want to trade.
- `order_buy_limit(symbol, quantity, limitPrice, account_number=None, timeInForce='gtc', extendedHours=False, jsonify=True)` — Submits a limit order to be executed once a certain price is reached.
- `order_buy_market(symbol, quantity, account_number=None, timeInForce='gtc', extendedHours=False, jsonify=True)` — Submits a market order to be executed immediately.
- `order_buy_option_limit(positionEffect, creditOrDebit, price, symbol, quantity, expirationDate, strike, optionType='both', account_number=None, timeInForce='gtc', jsonify=True)` — Submits a limit order for an option. i.e. place a long call or a long put.
- `order_buy_option_stop_limit(positionEffect, creditOrDebit, limitPrice, stopPrice, symbol, quantity, expirationDate, strike, optionType='both', account_number=None, timeInForce='gtc', jsonify=True)` — Submits a stop order to be turned into a limit order once a certain stop price is reached.
- `order_buy_stop_limit(symbol, quantity, limitPrice, stopPrice, account_number=None, timeInForce='gtc', extendedHours=False, jsonify=True)` — Submits a stop order to be turned into a limit order once a certain stop price is reached.
- `order_buy_stop_loss(symbol, quantity, stopPrice, account_number=None, timeInForce='gtc', extendedHours=False, jsonify=True)` — Submits a stop order to be turned into a market order once a certain stop price is reached.
- `order_buy_trailing_stop(symbol, quantity, trailAmount, trailType='percentage', timeInForce='gtc', extendedHours=False, jsonify=True)` — Submits a trailing stop buy order to be turned into a market order when traling stop price reached.
- `order_crypto(symbol, side, quantityOrPrice, amountIn='quantity', limitPrice=None, timeInForce='gtc', jsonify=True)` — Submits an order for a crypto.
- `order_option_credit_spread(price, symbol, quantity, spread, timeInForce='gtc', account_number=None, jsonify=True)` — Submits a limit order for an option credit spread.
- `order_option_debit_spread(price, symbol, quantity, spread, timeInForce='gtc', account_number=None, jsonify=True)` — Submits a limit order for an option debit spread.
- `order_option_spread(direction, price, symbol, quantity, spread, account_number=None, timeInForce='gtc', jsonify=True)` — Submits a limit order for an option spread. i.e. place a debit / credit spread
- `order_sell_crypto_by_price(symbol, amountInDollars, timeInForce='gtc', jsonify=True)` — Submits a market order for a crypto by specifying the amount in dollars that you want to trade.
- `order_sell_crypto_by_quantity(symbol, quantity, timeInForce='gtc', jsonify=True)` — Submits a market order for a crypto by specifying the decimal amount of shares to buy.
- `order_sell_crypto_limit(symbol, quantity, limitPrice, timeInForce='gtc', jsonify=True)` — Submits a limit order for a crypto by specifying the decimal amount of shares to sell.
- `order_sell_crypto_limit_by_price(symbol, amountInDollars, limitPrice, timeInForce='gtc', jsonify=True)` — Submits a limit order for a crypto by specifying the decimal price to sell.
- `order_sell_fractional_by_price(symbol, amountInDollars, account_number=None, timeInForce='gfd', extendedHours=False, jsonify=True)` — Submits a market order to be executed immediately for fractional shares by specifying the amount in dollars that you want to trade.
- `order_sell_fractional_by_quantity(symbol, quantity, account_number=None, timeInForce='gfd', priceType='bid_price', extendedHours=False, jsonify=True, market_hours='regular_hours')` — Submits a market order to be executed immediately for fractional shares by specifying the amount that you want to trade.
- `order_sell_limit(symbol, quantity, limitPrice, account_number=None, timeInForce='gtc', extendedHours=False, jsonify=True)` — Submits a limit order to be executed once a certain price is reached.
- `order_sell_market(symbol, quantity, account_number=None, timeInForce='gtc', extendedHours=False, jsonify=True)` — Submits a market order to be executed immediately.
- `order_sell_option_limit(positionEffect, creditOrDebit, price, symbol, quantity, expirationDate, strike, optionType='both', account_number=None, timeInForce='gtc', jsonify=True)` — Submits a limit order for an option. i.e. place a short call or a short put.
- `order_sell_option_stop_limit(positionEffect, creditOrDebit, limitPrice, stopPrice, symbol, quantity, expirationDate, strike, optionType='both', account_number=None, timeInForce='gtc', jsonify=True)` — Submits a stop order to be turned into a limit order once a certain stop price is reached.
- `order_sell_stop_limit(symbol, quantity, limitPrice, stopPrice, account_number=None, timeInForce='gtc', extendedHours=False, jsonify=True)` — Submits a stop order to be turned into a limit order once a certain stop price is reached.
- `order_sell_stop_loss(symbol, quantity, stopPrice, account_number=None, timeInForce='gtc', extendedHours=False, jsonify=True)` — Submits a stop order to be turned into a market order once a certain stop price is reached.
- `order_sell_trailing_stop(symbol, quantity, trailAmount, trailType='percentage', timeInForce='gtc', extendedHours=False, jsonify=True)` — Submits a trailing stop sell order to be turned into a market order when traling stop price reached.
- `order_trailing_stop(symbol, quantity, side, trailAmount, trailType='percentage', account_number=None, timeInForce='gtc', extendedHours=False, jsonify=True)` — Submits a trailing stop order to be turned into a market order when traling stop price reached.

## crypto (8)

- `get_crypto_currency_pairs(info=None)` — Gets a list of all the cypto currencies that you can trade.
- `get_crypto_historicals(symbol, interval='hour', span='week', bounds='24_7', info=None)` — Gets historical information about a crypto including open price, close price, high price, and low price.
- `get_crypto_id(symbol)` — Gets the Robinhood ID of the given cryptocurrency used to make trades.
- `get_crypto_info(symbol, info=None)` — Gets information about a crpyto currency.
- `get_crypto_positions(info=None)` — Returns crypto positions for the account.
- `get_crypto_quote(symbol, info=None)` — Gets information about a crypto including low price, high price, and open price
- `get_crypto_quote_from_id(id, info=None)` — Gets information about a crypto including low price, high price, and open price. Uses the id instead of crypto ticker.
- `load_crypto_profile(info=None)` — Gets the information associated with the crypto account.

## export (5)

- `create_absolute_csv(dir_path, file_name, order_type)` — Creates a filepath given a directory and file name.
- `export_completed_crypto_orders(dir_path, file_name=None)` — Write all completed crypto orders to a csv file
- `export_completed_option_orders(dir_path, file_name=None)` — Write all completed option orders to a csv
- `export_completed_stock_orders(dir_path, file_name=None, account_number=None)` — Write all completed orders to a csv file
- `fix_file_extension(file_name)` — Takes a file extension and makes it end with .csv

**Total: 168**
