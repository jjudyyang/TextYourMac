from datetime import date, timedelta

def get_events_two_weeks_from_now():
    target_date = date.today() + timedelta(days=14)

    # Fake data for now. Later this function will call Google Calendar.
    events = []

    return {
        "date": target_date.isoformat(),
        "events": events,
    }
