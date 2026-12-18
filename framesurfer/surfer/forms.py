from ipaddress import IPv4Address, IPv4Network
import re

from django import forms
from django.conf import settings

from .services import SERVICES
from .museums import COLLECTIONS
from .models import FrameTV, Provider, Rotation


class TVForm(forms.ModelForm):
    api_service = forms.ModelChoiceField(Provider.objects.filter(kind__in=SERVICES),
                                         empty_label=None, label="Photo service")
    topics = forms.CharField(required=False, max_length=200,
                             help_text="Commons only. Up to five comma-separated subjects. Blank picks a landscape topic. Enter Earthrise for the test photo.")
    collections = forms.MultipleChoiceField(
        choices=[(key, label) for key, (label, _) in COLLECTIONS.items()],
        required=False, widget=forms.CheckboxSelectMultiple,
        help_text="For Curated museums, select one or more collections. Topics are ignored.")
    matte_options = forms.ChoiceField(choices=[
        ("none", "No matte"), ("shadowbox_polar", "Polar shadowbox"),
        ("modern_polar", "Polar modern"),
    ], initial="none", label="Matte")

    def clean(self) -> dict:
        """Require a selection for museum transfers."""
        data = super().clean()
        if getattr(data.get("api_service"), "kind", None) == "museum" and not data.get("collections"):
            self.add_error("collections", "Select at least one museum collection.")
        return data

    def clean_ip_address(self):
        address = IPv4Address(self.cleaned_data["ip_address"])
        private = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        for cidr in settings.TV_NETWORKS:
            network = IPv4Network(cidr.strip())
            if (any(network.subnet_of(IPv4Network(block)) for block in private)
                    and address in network and address != network.broadcast_address
                    and int(address) - int(network.network_address) > 1):
                if FrameTV.objects.exclude(pk=self.instance.pk).filter(ip_address=str(address)).exists():
                    raise forms.ValidationError("This TV address is already registered.")
                return str(address)
        raise forms.ValidationError("Use a TV address on an allowed LAN subnet, excluding the gateway.")

    def clean_topics(self):
        value = self.cleaned_data["topics"]
        parts = [part.strip() for part in value.split(",")]
        if value and (len(parts) > 5 or any(not re.fullmatch(r"[\w][\w '’-]{0,59}", p) for p in parts)):
            raise forms.ValidationError("Use one to five subjects of up to 60 characters each.")
        return ", ".join(parts)

    class Meta:
        model = FrameTV
        fields = ["name", "ip_address", "api_service", "topics", "collections", "matte_options"]


def configuration(tv):
    data = {key: getattr(tv, key) for key in TVForm.Meta.fields}
    data.update(api_service=tv.api_service_id, matte_options=tv.matte_options or "none")
    return TVForm(data, instance=tv)


class RotationForm(forms.ModelForm):
    """Validate a TV's schedule and explicit remote cleanup permission."""

    class Meta:
        """Expose only settings controlled by the owner."""

        model = Rotation
        fields = ["enabled", "minutes", "limit", "prune"]
