from backend.core.models import SystemConfiguration


def current():
    row=SystemConfiguration.objects.filter(key='workbench').first()
    return row.values if row else {}
