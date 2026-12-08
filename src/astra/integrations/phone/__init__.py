"""
Phone & Android Integration for Astra 2.0 via KDE Connect.
"""

from astra.integrations.phone.client import KDEConnectClient
from astra.integrations.phone.contacts import ContactsManager
from astra.integrations.phone.sms import SMSManager
from astra.integrations.phone.calls import CallManager
from astra.integrations.phone.termux import TermuxClient
from astra.integrations.phone.service import PhoneIntegrationService

__all__ = [
    "KDEConnectClient",
    "ContactsManager",
    "SMSManager",
    "CallManager",
    "TermuxClient",
    "PhoneIntegrationService",
]
