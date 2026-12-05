from hopin.stage.stage import RoomState

TABLE = "a" * 32
SOURCE = f"https://skat.example/t/{TABLE}"


def test_every_change_of_a_room_gives_it_a_higher_revision():
    attached = RoomState().attached(app="skat", table=TABLE, source=SOURCE, opener="opener")
    detached = attached.detached()

    assert attached.revision < detached.revision
    assert detached.attachment is None
