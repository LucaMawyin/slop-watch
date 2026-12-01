import pandas as pd
import numpy as np
from datetime import date, datetime
from collections.abc import Mapping

def json_safe(value):

    # NumPy arrays
    if isinstance(value, np.ndarray):
        return json_safe(value.tolist())

    # NumPy scalar types
    if isinstance(value, np.generic):
        return json_safe(value.item())

    # Dictionaries
    if isinstance(value, Mapping):
        return {
            str(key): json_safe(item)
            for key, item in value.items()
        }

    # Lists and tuples
    if isinstance(value, (list, tuple)):
        return [
            json_safe(item)
            for item in value
        ]

    # Pandas timestamps
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat()

    # Missing values
    if value is None or value is pd.NA or value is pd.NaT:
        return None

    if isinstance(value, float) and not np.isfinite(value):
        return None

    return value