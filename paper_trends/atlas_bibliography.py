"""Public bibliographic fields shared by the archive and the static exporter."""

import json
import re
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit


# Exact scholarly hosts. Metadata may contain tracking parameters and redirect URLs.
PUBLIC_HOSTS = set(
    """
openaccess.thecvf.com proceedings.neurips.cc papers.neurips.cc papers.nips.cc
datasets-benchmarks-proceedings.neurips.cc neurips.cc openreview.net proceedings.mlr.press raw.githubusercontent.com
ojs.aaai.org cdn.aaai.org doi.org dx.doi.org www.ijcai.org www.ecva.net eccv.ecva.net
iclr.cc arxiv.org export.arxiv.org 2026.acmmm.org roboticsproceedings.org
www.roboticsproceedings.org www.auai.org auai.org aclanthology.org dblp.org
www.nature.com nature.com media.nature.com www.science.org science.org
advances.sciencemag.org science.sciencemag.org stm.sciencemag.org immunology.sciencemag.org
robotics.sciencemag.org stke.sciencemag.org
ieeexplore.ieee.org www.computer.org computer.org www.ieee-ras.org
link.springer.com journals.sagepub.com onlinelibrary.wiley.com advanced.onlinelibrary.wiley.com
www.sciencedirect.com sciencedirect.com linkinghub.elsevier.com dl.acm.org
direct.mit.edu aclweb.org jmlr.org www.jmlr.org jair.org www.jair.org
europepmc.org www.ebi.ac.uk pmc.ncbi.nlm.nih.gov pubmed.ncbi.nlm.nih.gov www.ncbi.nlm.nih.gov
journals.plos.org www.mdpi.com www.frontiersin.org hal.science hal.archives-ouvertes.fr
escholarship.org www.biorxiv.org www.medrxiv.org www.researchsquare.com
zenodo.org osf.io figshare.com psyarxiv.com chemrxiv.org hdl.handle.net
kclpure.kcl.ac.uk ora.ox.ac.uk authors.library.caltech.edu www.repository.cam.ac.uk
discovery.ucl.ac.uk dspace.mit.edu www.pure.ed.ac.uk research-information.bris.ac.uk
eprints.gla.ac.uk biblio.ugent.be eprints.whiterose.ac.uk lirias.kuleuven.be digital.csic.es
scholarlypublications.universiteitleiden.nl orca.cardiff.ac.uk www.dora.lib4ri.ch
ore.exeter.ac.uk research-repository.st-andrews.ac.uk www.research-collection.ethz.ch
pure.rug.nl eprints.soton.ac.uk dr.ntu.edu.sg repository.kaust.edu.sa repository.ubn.ru.nl
nottingham-repository.worktribe.com pure.manchester.ac.uk ueaeprints.uea.ac.uk
dspace.library.uu.nl centaur.reading.ac.uk helda.helsinki.fi www.zora.uzh.ch
researchonline.lshtm.ac.uk dash.harvard.edu repository.kulib.kyoto-u.ac.jp
infoscience.epfl.ch pure.mpg.de strathprints.strath.ac.uk cdr.lib.unc.edu wrap.warwick.ac.uk
push-zb.helmholtz-muenchen.de www.duo.uio.no bib-pubdb1.desy.de
digitalcommons.unl.edu ro.uow.edu.au www.osti.gov
""".split()
)

QUERY_RULES = {
    "openreview.net": {"id": r"[A-Za-z0-9_-]{1,160}", "name": r"[A-Za-z0-9_.-]{1,80}"},
    "ieeexplore.ieee.org": {
        k: r"\d{1,15}" for k in ("arnumber", "isnumber", "punumber")
    },
    "europepmc.org": {"pdf": "render", "fullText": "xml"},
    "www.ebi.ac.uk": {"format": "pdf|xml|json"},
    "www.ncbi.nlm.nih.gov": {"report": "classic|reader|pdf"},
    "pmc.ncbi.nlm.nih.gov": {"report": "classic|reader|pdf"},
    "journals.plos.org": {"id": r"10\.\d{4,9}/[\w.()/-]+", "type": "printable"},
    "www.sciencedirect.com": {"download": "true|1", "isDTMRedir": "true"},
    "www.science.org": {"download": "true|1"},
    "authors.library.caltech.edu": {"download": "1"},
    "ora.ox.ac.uk": {
        "file_format": "pdf",
        "type_of_work": "Journal article",
        "safe_filename": r"[\w .()-]{1,150}\.pdf",
    },
    "dspace.library.uu.nl": {"sequence": r"\d{1,4}", "isAllowed": "y"},
    "push-zb.helmholtz-muenchen.de": {"id": r"\d{1,12}"},
    "digitalcommons.unl.edu": {"article": r"\d{1,10}", "context": r"[\w-]{1,80}"},
    "ro.uow.edu.au": {"article": r"\d{1,10}", "context": r"[\w-]{1,80}"},
}


def doi_value(value):
    raw = str(value or "").strip()
    raw = re.sub(r"^doi:\s*", "", raw, flags=re.I)
    if raw.lower().startswith(("http://", "https://")):
        try:
            u = urlsplit(raw)
            raw = (
                unquote(u.path.lstrip("/"))
                if u.netloc.lower() in {"doi.org", "dx.doi.org"}
                else ""
            )
        except ValueError:
            return ""
    return raw if re.fullmatch(r"10\.\d{4,9}/[^\s?#\\]{1,1500}", raw, re.I) else ""


def approved_url(url):
    if not isinstance(url, str) or not url or re.search(r"[\x00-\x20\x7f\\]", url):
        return ""
    try:
        p = urlsplit(url)
        host = (p.hostname or "").lower()
        if (
            p.scheme not in {"http", "https"}
            or p.netloc.lower() != host
            or host not in PUBLIC_HOSTS
        ):
            return ""
        if host == "raw.githubusercontent.com" and not re.fullmatch(
            r"/mlresearch/v\d+/(?:main|master)/assets/([A-Za-z0-9_-]+)/\1\.pdf", p.path
        ):
            return ""
        if host in {"doi.org", "dx.doi.org"}:
            doi = doi_value(unquote(p.path.lstrip("/")))
            return "https://doi.org/" + quote(doi, safe="/:().-_;") if doi else ""
        qs = {}
        rules = QUERY_RULES.get(host, {})
        for key, value in parse_qsl(p.query, max_num_fields=80):
            if key in rules and re.fullmatch(rules[key], value):
                qs.setdefault(key, value)
        if (
            host == "openreview.net"
            and p.path.rstrip("/") in {"/pdf", "/forum", "/attachment"}
            and "id" not in qs
        ):
            return ""
        if (
            host == "ieeexplore.ieee.org"
            and p.path.lower().endswith("/stamp.jsp")
            and "arnumber" not in qs
        ):
            return ""
        return urlunsplit(("https", host, p.path, urlencode(qs), ""))
    except (ValueError, UnicodeError):
        return ""


def public_url(url, doi="", arxiv=""):
    landing = approved_url(url)
    if landing:
        return landing
    doi = doi_value(doi)
    if doi:
        return "https://doi.org/" + quote(doi, safe="/:().-_;")
    if arxiv and re.fullmatch(
        r"(?:\d{4}\.\d{4,5}|[a-z.-]+/\d{7})(?:v\d+)?", arxiv, re.I
    ):
        return "https://arxiv.org/abs/" + arxiv
    return ""


def open_full_text_url(url):
    result = approved_url(url)
    if result:
        path = unquote(urlsplit(result).path)
        if re.search(
            r"(?:[_./-]MOESM\d+[_./-]|/suppl(?:ementary|ement)?[_/-]|[_-](?:suppl|supplementary)(?:[_-](?:material|info|appendix))?\d*\.pdf$)",
            path,
            re.I,
        ):
            return ""
    return result


def author_names(value):
    if isinstance(value, str):
        raw = value.strip()
        if raw.startswith("["):
            try:
                value = json.loads(raw)
            except ValueError:
                value = raw
        if isinstance(value, str):
            value = re.split(r"[;；]", value)
    names = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, dict):
            item = (
                item.get("name")
                or item.get("display_name")
                or " ".join(str(item[k]) for k in ("given", "family") if item.get(k))
            )
        if isinstance(item, str) and item.strip():
            names.append(item.strip())
    return names
