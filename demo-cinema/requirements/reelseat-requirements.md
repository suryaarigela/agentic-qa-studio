# ReelSeat Online Ticketing – Business Requirements

Version 1.2 · Fictional demo document for Agentic QA Studio (requirements-based testing).

## 1. Scope

ReelSeat lets a customer pick a movie, choose a showtime, select adult and child tickets
and pay online. This document lists the rules the booking page (book.html) must follow.
Requirement ids are cited by test cases for traceability.

## 2. Showtimes

REQ-SHOW-01: The booking page lists every showtime of the selected movie as a button.
REQ-SHOW-02: A sold-out showtime is shown with the text "(Sold out)" and its button is disabled, so it cannot be selected.
REQ-SHOW-03: After the customer clicks a showtime, the page confirms the choice with the text "Selected showtime: <time>", for example "Selected showtime: 2:00 PM".
REQ-SHOW-04: If the customer clicks "Continue to checkout" without choosing a showtime, the page shows "Please choose a showtime." and checkout does not open.

## 3. Ticket pricing

REQ-PRC-01: An adult ticket costs $14.00.
REQ-PRC-02: A child ticket costs $9.00. Child tickets must be charged at the child price in every amount shown, including the order total.
REQ-PRC-03: A booking fee of $1.50 is charged per ticket, for adult and child tickets alike.
REQ-PRC-04: The order total is (adults × $14.00) + (children × $9.00) + (all tickets × $1.50) and is shown as "Total: $X.XX".
Acceptance example: 2 adult tickets and 1 child ticket give "Total: $41.50" (28.00 + 9.00 + 4.50).
Acceptance example: 1 adult ticket gives "Total: $15.50".
Acceptance example: 2 child tickets give "Total: $21.00".
REQ-PRC-05: The order summary updates immediately when ticket quantities change, without reloading the page.

## 4. Ticket limits

REQ-LIM-01: An order needs at least one ticket. With zero tickets, "Continue to checkout" shows "Please select at least one ticket."
REQ-LIM-02: An order may contain at most 8 tickets. With more than 8, "Continue to checkout" shows "You can buy at most 8 tickets per order."
REQ-LIM-03: When the order is valid, "Continue to checkout" shows "Tickets reserved for 10 minutes. Please complete checkout." and opens the checkout form.

## 5. Checkout

REQ-CHK-01: Checkout asks for the customer's "Full name" and "Email".
REQ-CHK-02: If the full name is empty, "Purchase tickets" shows "Please enter your full name." and the purchase is not completed.
REQ-CHK-03: The email address is mandatory and must be a valid address (for example name@example.com). If it is empty or invalid, "Purchase tickets" must show an error asking for a valid email and the purchase must not be completed.
REQ-CHK-04: A successful purchase shows "Purchase complete!" with the number of tickets, the movie, the showtime, the order total and a confirmation code starting with "RS-".

## 6. Navigation

REQ-NAV-01: The site header links "Now Showing", "Theaters", "Gift Cards" and "Help" open working pages (no "404" error page).
REQ-NAV-02: The "Back to movies" link on the booking page returns to the Now Showing page.

## 7. Out of scope

Payment card processing, seat maps, user accounts and refunds are out of scope for this release.
