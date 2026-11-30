"""Literal route labels and readable booking timelines."""

LABELS = {
    "off": "SAME DESK",
    "room-only": "ROOM",
    "library-only": "LIBRARY",
    "city-hopping": "CITY",
}


def scope_label(plan):
    return LABELS[plan.scope]


def itinerary_key(plan):
    return "|".join(
        f"{stay.library.id}/{stay.room.resource_type}/{stay.desks[0].resource_id}/{stay.start.isoformat()}/{stay.end.isoformat()}"
        for stay in plan.stays
    )


def route_label(plan):
    libraries = list(dict.fromkeys(stay.library.primary_name for stay in plan.stays))
    rooms = list(dict.fromkeys(stay.room.localized_description for stay in plan.stays))
    return " -> ".join(libraries) + " / " + " -> ".join(rooms)


def describe_itinerary(plan, *, compact=False):
    lines = [
        f"{scope_label(plan)} / {plan.score:.1f} points",
        f"{plan.start:%H:%M}-{plan.end:%H:%M} / {plan.seated_minutes} min seated",
        f"{plan.hops} hop{'s' if plan.hops != 1 else ''} / {plan.gap_minutes} min gaps",
    ]
    for index, stay in enumerate(plan.stays):
        if index:
            transfer = plan.transfers[index - 1]
            label = f"{transfer.gap_minutes} min gap"
            if transfer.travel_estimated:
                label += f" / walk ~{transfer.travel_minutes} min"
            lines.append(
                f"  {transfer.start:%H:%M}-{transfer.end:%H:%M}  {label}"
                if transfer.gap_minutes
                else f"  {transfer.start:%H:%M}  Switch desk"
            )
        lines.append(
            f"{stay.start:%H:%M}-{stay.end:%H:%M}  {stay.desks[0].resource_name}"
        )
        if not compact:
            lines.append(
                f"  {stay.library.primary_name} / {stay.room.localized_description}"
            )
            lines.append(f"  Desk ID {stay.desks[0].resource_id}")
            if stay.room.localized_subdescription:
                lines.append(f"  {stay.room.localized_subdescription}")
    if not compact:
        lines.append("\nCandidates from the loaded snapshot; recheck before booking.")
        if any(transfer.travel_estimated for transfer in plan.transfers):
            lines.append(
                "Walking uses a distance estimate, not a verified street route."
            )
    return "\n".join(lines)
