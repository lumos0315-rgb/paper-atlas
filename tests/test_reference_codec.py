import pytest
from embodied_research.reference_codec import ReferenceCodec

D = "D946eed806bc469cbf14f2125"
K = "K" + 24 * "a"


def test_source_ids_roundtrip_and_verbatim_fields_stay_byte_identical():
    data = {
        D: {"paper": D, "evidence": [K, D + "N1"], "text": D, "quote": "literal REFE1"}
    }
    codec = ReferenceCodec(data)
    wire = codec.encode(data)
    assert D not in wire and wire["REFP1"]["paper"] == "REFP1"
    assert wire["REFP1"]["text"] == D and wire["REFP1"]["quote"] == "literal REFE1"
    assert codec.decode(wire) == data


def test_different_source_binding_cannot_share_a_decoded_cache():
    a = ReferenceCodec({"paper": D})
    b = ReferenceCodec({"paper": "D" + 24 * "b"})
    assert a.encode({"paper": D}) == b.encode({"paper": "D" + 24 * "b"})
    assert a.binding != b.binding


def test_unknown_transport_reference_is_rejected():
    codec = ReferenceCodec({"paper": D})
    with pytest.raises(ValueError):
        codec.decode({"papers": ["REFP99"]})


def test_generated_prose_restores_references_but_not_quoted_experimental_labels():
    codec = ReferenceCodec({"paper": D, "source_refs": [K]})
    value = codec.decode(
        {
            "comparison": "REFP1的方法得到REFE1支持。",
            "quote": "REFE1 is a literal experimental label.",
        }
    )
    assert value["comparison"] == D + "的方法得到" + K + "支持。"
    assert value["quote"] == "REFE1 is a literal experimental label."


def test_external_paper_identity_and_its_evidence_have_distinct_batch_aliases():
    from embodied_research.reference_codec import ReferenceCodec

    evidence = "W" + "a" * 20
    external = "WEB:" + evidence
    codec = ReferenceCodec({"papers": [D, external], "source_refs": [evidence]})
    assert codec.encode([D, external, evidence]) == ["REFP1", "REFP2", "REFE1"]
    assert codec.decode({"reason": "See REFP2", "source_refs": ["REFE1"]}) == {
        "reason": "See " + external,
        "source_refs": [evidence],
    }
    with pytest.raises(ValueError, match="Unknown source"):
        codec.decode({"reason": "See REFP3", "source_refs": ["REFE1"]})
