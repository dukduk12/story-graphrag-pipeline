import os
import re
import json
import hashlib
import yaml
import docx
from typing import TypedDict, List, Dict, Any
from dotenv import load_dotenv

# LangChain / LangGraph imports
from langgraph.graph import StateGraph, START, END
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import SystemMessage, HumanMessage
from neo4j import GraphDatabase

# Load settings & env
load_dotenv()

class PipelineState(TypedDict):
    file_path: str
    raw_text: str
    chunks: List[str]
    entities: List[Dict[str, Any]]
    relationships: List[Dict[str, Any]]
    loaded_success: bool

def load_settings(settings_path="working_directory/settings.yaml"):
    """Loads configuration and replaces environment variable placeholders."""
    with open(settings_path, "r", encoding="utf-8") as f:
        content = f.read()
    
    # Replace ${VAR} placeholder with environment variables
    def replace_env(match):
        env_var = match.group(1)
        return os.environ.get(env_var, "")
    
    content = re.sub(r"\$\{([^}]+)\}", replace_env, content)
    return yaml.safe_load(content)

def read_docx(file_path):
    """Extracts text and table rows from a .docx file."""
    doc = docx.Document(file_path)
    full_text = []
    
    for para in doc.paragraphs:
        if para.text.strip():
            full_text.append(para.text)
            
    for table in doc.tables:
        for row in table.rows:
            row_text = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if row_text:
                full_text.append(" | ".join(row_text))
                
    return "\n\n".join(full_text)

def chunk_text(text: str, size: int, overlap: int) -> list[str]:
    """Splits text into overlapping chunks. Size/overlap are approximated for tokens."""
    char_size = int(size * 1.5)
    char_overlap = int(overlap * 1.5)
    
    chunks = []
    start = 0
    while start < len(text):
        end = start + char_size
        chunks.append(text[start:end])
        if end >= len(text):
            break
        start += (char_size - char_overlap)
    return chunks

def get_cache_path(chunk_text, system_prompt, cache_dir="cache"):
    """Generates unique file path for caching based on MD5 of prompt and chunk."""
    os.makedirs(cache_dir, exist_ok=True)
    hash_input = (chunk_text + system_prompt).encode("utf-8")
    hash_val = hashlib.md5(hash_input).hexdigest()
    return os.path.join(cache_dir, f"{hash_val}.json")

# ==================== LangGraph Nodes ====================

def extract_text_node(state: PipelineState) -> Dict[str, Any]:
    """Node: Reads input document and stores text."""
    file_path = state.get("file_path", "input/초기 설정.docx")
    print(f"[Node: extract_text] Reading document: {file_path}")
    raw_text = read_docx(file_path)
    return {"raw_text": raw_text}

def chunk_text_node(state: PipelineState) -> Dict[str, Any]:
    """Node: Splits raw text into chunks."""
    settings = load_settings()
    chunk_size = settings["chunking"]["size"]
    chunk_overlap = settings["chunking"]["overlap"]
    
    raw_text = state.get("raw_text", "")
    print(f"[Node: chunk_text] Splitting text into chunks (size={chunk_size}, overlap={chunk_overlap})...")
    chunks = chunk_text(raw_text, chunk_size, chunk_overlap)
    print(f"[Node: chunk_text] Created {len(chunks)} chunks.")
    return {"chunks": chunks}

def extract_graph_node(state: PipelineState) -> Dict[str, Any]:
    """Node: Loops through chunks and calls LLM to extract graph. Uses local caching."""
    settings = load_settings()
    api_key = settings["completion_models"]["default_completion_model"]["api_key"]
    model_name = settings["completion_models"]["default_completion_model"]["model"]
    cache_dir = settings["cache"]["storage"]["base_dir"]
    
    prompt_rel_path = settings["extract_graph"]["prompt"]
    prompt_path = os.path.join("working_directory", prompt_rel_path)
    with open(prompt_path, "r", encoding="utf-8") as f:
        system_prompt = f.read()
        
    if not api_key:
        raise ValueError("GRAPHRAG_API_KEY is not configured.")
        
    # Setup LLM with fallback support
    primary_llm = ChatAnthropic(
        model=model_name,
        anthropic_api_key=api_key,
        max_tokens=4000,
        temperature=0.0
    )
    fallback_llm = ChatAnthropic(
        model="claude-3-5-haiku-20241022",
        anthropic_api_key=api_key,
        max_tokens=4000,
        temperature=0.0
    )
    llm = primary_llm.with_fallbacks([fallback_llm])
    
    chunks = state.get("chunks", [])
    all_entities = []
    all_relationships = []
    
    print(f"[Node: extract_graph] Processing {len(chunks)} chunks...")
    for i, chunk in enumerate(chunks):
        print(f"  -> Processing chunk {i+1}/{len(chunks)}")
        
        # Check cache
        cache_file = get_cache_path(chunk, system_prompt, cache_dir)
        if os.path.exists(cache_file):
            print(f"    [Cache Hit] Using local cache: {cache_file}")
            with open(cache_file, "r", encoding="utf-8") as f:
                graph_data = json.load(f)
        else:
            print(f"    [Cache Miss] Querying Claude API...")
            user_prompt = f"""Below is a text chunk from the story settings.
Extract entities and relationships from this text following the system instructions.
You MUST respond ONLY with a JSON object in the following format. Do not add any markdown blocks (like ```json), explanations, or notes.

Required JSON format:
{{
  "entities": [
    {{
      "name": "Entity Name",
      "type": "character | faction | foreshadowing | historical_context | location | event | item",
      "description": "Detailed description of the entity in Korean or English"
    }}
  ],
  "relationships": [
    {{
      "source": "Source Entity Name",
      "target": "Target Entity Name",
      "description": "Detailed description of their relationship and context in Korean or English"
    }}
  ]
}}

Text Chunk:
{chunk}
"""
            # Call Claude via LangChain (triggers automatic LangSmith tracing)
            messages = [
                SystemMessage(content=system_prompt),
                HumanMessage(content=user_prompt)
            ]
            response = llm.invoke(messages)
            response_text = response.content.strip()
            
            # Extract JSON from markdown tags if needed
            clean_text = response_text
            if clean_text.startswith("```"):
                lines = clean_text.splitlines()
                if lines[0].startswith("```"):
                    lines = lines[1:]
                if lines[-1].startswith("```"):
                    lines = lines[:-1]
                clean_text = "\n".join(lines).strip()
                
            try:
                graph_data = json.loads(clean_text)
            except json.JSONDecodeError as je:
                print("Failed to parse JSON response. Raw output:")
                print(response_text)
                raise ValueError(f"Failed to parse LLM response as JSON: {je}")
                
            # Write to cache
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(graph_data, f, ensure_ascii=False, indent=2)
                
        entities = graph_data.get("entities", [])
        relationships = graph_data.get("relationships", [])
        print(f"    Extracted {len(entities)} entities, {len(relationships)} relationships.")
        
        all_entities.extend(entities)
        all_relationships.extend(relationships)
        
    return {"entities": all_entities, "relationships": all_relationships}

def load_to_neo4j_node(state: PipelineState) -> Dict[str, Any]:
    """Node: Connects to Neo4j and loads the extracted graph data."""
    entities = state.get("entities", [])
    relationships = state.get("relationships", [])
    
    neo4j_uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    neo4j_user = os.environ.get("NEO4J_USERNAME", "neo4j")
    neo4j_pass = os.environ.get("NEO4J_PASSWORD", "test1234")
    
    print(f"[Node: load_to_neo4j] Connecting to Neo4j database...")
    driver = GraphDatabase.driver(neo4j_uri, auth=(neo4j_user, neo4j_pass))
    
    valid_labels = {
        "character": "Character",
        "faction": "Faction",
        "foreshadowing": "Foreshadowing",
        "historical_context": "HistoricalContext",
        "location": "Location",
        "event": "Event",
        "item": "Item"
    }
    
    with driver.session() as session:
        # Load Entities
        print(f"[Node: load_to_neo4j] Merging {len(entities)} entities...")
        for ent in entities:
            name = ent.get("name")
            type_str = ent.get("type", "other").lower()
            description = ent.get("description", "")
            
            if not name:
                continue
                
            label = valid_labels.get(type_str, "Other")
            
            query = f"""
            MERGE (e:{label}:Entity {{name: $name}})
            SET e.type = $type
            WITH e
            SET e.description = CASE 
                WHEN e.description IS NULL THEN $description 
                WHEN e.description = $description THEN e.description
                ELSE e.description + " | " + $description 
            END
            """
            session.run(query, name=name, type=type_str, description=description)
            
        # Load Relationships
        print(f"[Node: load_to_neo4j] Merging {len(relationships)} relationships...")
        for rel in relationships:
            source = rel.get("source")
            target = rel.get("target")
            description = rel.get("description", "")
            
            if not source or not target:
                continue
                
            query = """
            MERGE (s:Entity {name: $source})
            MERGE (t:Entity {name: $target})
            MERGE (s)-[r:RELATED]->(t)
            SET r.description = CASE 
                WHEN r.description IS NULL THEN $description
                WHEN r.description = $description THEN r.description
                ELSE r.description + " | " + $description
            END
            """
            session.run(query, source=source, target=target, description=description)
            
    driver.close()
    print("[Node: load_to_neo4j] Neo4j load successful.")
    return {"loaded_success": True}

# ==================== Build & Compile Workflow ====================

def build_workflow():
    builder = StateGraph(PipelineState)
    
    # Add nodes
    builder.add_node("extract_text", extract_text_node)
    builder.add_node("chunk_text", chunk_text_node)
    builder.add_node("extract_graph", extract_graph_node)
    builder.add_node("load_to_neo4j", load_to_neo4j_node)
    
    # Add edges
    builder.add_edge(START, "extract_text")
    builder.add_edge("extract_text", "chunk_text")
    builder.add_edge("chunk_text", "extract_graph")
    builder.add_edge("extract_graph", "load_to_neo4j")
    builder.add_edge("load_to_neo4j", END)
    
    return builder.compile()

def main():
    print("=== Starting LangGraph RAG Pipeline ===")
    
    # Initialize inputs
    initial_state: PipelineState = {
        "file_path": "input/초기 설정.docx",
        "raw_text": "",
        "chunks": [],
        "entities": [],
        "relationships": [],
        "loaded_success": False
    }
    
    workflow = build_workflow()
    
    # Run the workflow
    # This automatically invokes LangSmith traces if configured in .env
    final_output = workflow.invoke(initial_state)
    
    print("\n=== Pipeline Execution Summary ===")
    print(f"Total chunks processed: {len(final_output.get('chunks', []))}")
    print(f"Total entities extracted: {len(final_output.get('entities', []))}")
    print(f"Total relationships extracted: {len(final_output.get('relationships', []))}")
    print(f"Neo4j Load Success: {final_output.get('loaded_success', False)}")

if __name__ == "__main__":
    main()
