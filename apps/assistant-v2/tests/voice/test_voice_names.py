import pytest

from assistant.voice.names import Ambiguous, Customer, find_customer

CUSTOMERS = [
    Customer("zalo:111", "Lê Hương"),
    Customer("zalo:222", "Hương Giang"),
    Customer("zalo:333", "Chị Mai"),
    Customer("hoàng nam", "Hoàng Nam"),
    Customer("zalo:555", "Anh Minh"),
]


# --- main scenario ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "customer_id"),
    [
        ("Lê Hương", "zalo:111"),
        ("hương lê", "zalo:111"),
        ("Le Huong", "zalo:111"),
        ("Lê Hường", "zalo:111"),
        ("Mai", "zalo:333"),
        ("chi mai", "zalo:333"),
        ("Minh", "zalo:555"),
        ("Giang", "zalo:222"),
    ],
)
def test_a_name_said_another_way_finds_its_customer(said: str, customer_id: str) -> None:
    """Given a name in another order, without accents, misheard, without its title or in part, when it is looked up,
    then it finds the one customer it fits (voice-commands 4.1): protects the chef from repeating a plain command."""
    who = find_customer(said, CUSTOMERS)

    assert isinstance(who, Customer) and who.id == customer_id


def test_a_name_two_customers_share_is_ambiguous() -> None:
    """Given two customers named Hương, when only "Hương" is said, then both are named and none is chosen (4.2):
    protects a customer from a change meant for another."""
    assert find_customer("Hương", CUSTOMERS) == Ambiguous(("Lê Hương", "Hương Giang"))


def test_a_name_nobody_has_finds_nobody() -> None:
    """Given no customer named Tuấn, when it is looked up, then nobody is found (4.3, 4.4): protects against the
    nearest name taking the change."""
    assert find_customer("Tuấn", CUSTOMERS) is None


# --- edge cases -------------------------------------------------------------------------------------------------------


def test_a_title_is_dropped_only_at_the_start() -> None:
    """Given a customer "Anh Minh", when "Minh Anh" is said, then nobody is found (4.5): protects Anh Minh from a change
    meant for someone whose name is Minh Anh."""
    assert find_customer("Minh Anh", CUSTOMERS) is None


def test_the_exact_name_wins_over_a_part_of_one() -> None:
    """Given customers "Hương" and "Lê Hương", when "Hương" is said, then it is the first: protects a customer with a
    short name from being ambiguous for ever."""
    who = find_customer("Hương", [*CUSTOMERS, Customer("walk", "Hương")])

    assert isinstance(who, Customer) and who.id == "walk"


def test_a_customer_with_two_orders_that_day_counts_once() -> None:
    """Given one customer with a delivered order and an open one, when the name is said, then it is that customer:
    protects a second order of the day from being impossible to change by voice."""
    who = find_customer("Mai", [*CUSTOMERS, Customer("zalo:333", "Chị Mai")])

    assert isinstance(who, Customer)
