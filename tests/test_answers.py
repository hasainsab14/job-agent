from job_agent.apply.answers import lookup, normalize, pick_option


def test_rule_lookup():
    assert lookup("First Name*") == "Asha"
    assert lookup("Full name") == "Asha Rao"
    assert lookup("Email address") == "asha@example.com"
    assert lookup("Mobile phone number") == "9999999999"
    assert lookup("What is your notice period?") == "30"
    assert lookup("Expected CTC") == "30 LPA"
    assert lookup("Will you now or in the future require sponsorship?") == "No"
    assert lookup("Are you legally authorized to work in India?") == "Yes"
    assert lookup("LinkedIn Profile") == "https://linkedin.com/in/asha"
    assert lookup("GitHub URL") is None  # empty in answers.yaml -> unknown
    assert lookup("How many years of experience do you have with Kafka?") is None  # skill-specific -> LLM


def test_custom_fuzzy_lookup():
    assert lookup("Are you comfortable working night shifts") == "No"
    assert lookup("Are you comfortable working night-shifts?") == "No"


def test_pick_option():
    assert pick_option("yes", ["Select an option", "Yes", "No"]) == "Yes"
    assert pick_option("No", ["Yes, I am", "No, I am not"]) == "No, I am not"
    assert pick_option("6", ["0-2 years", "3-5 years", "6-10 years"]) == "6-10 years"
    assert pick_option("12", ["0-5", "10+ years"]) == "10+ years"
    assert pick_option("banana", ["Yes", "No"]) is None


def test_normalize():
    assert normalize("  Email Address * ") == "email address"
