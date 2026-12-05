"""Isolated customer projection; never mutates Product or catalog relationships."""
import json
import os
import sys
from neo4j import GraphDatabase

OWNER = 'atelier-phase31'


def project(tx, row):
    key, generation, payload = row['graph_key'], row['generation'], row['payload']
    record = tx.run('MERGE (c:Customer:AtelierCustomer {graph_key:$key}) '
                    'ON CREATE SET c.projection_owner=$owner, c.generation=0 '
                    'SET c.generation=c.generation '
                    'RETURN c.generation AS generation, c.projection_owner AS owner', key=key, owner=OWNER).single()
    if record['owner'] != OWNER:
        raise ValueError('Projection ownership conflict')
    if record['generation'] > generation:
        return
    tx.run('MATCH (c:AtelierCustomer {graph_key:$key})-[r]->() '
           'WHERE r.projection_owner=$owner DELETE r', key=key, owner=OWNER).consume()
    tx.run('MATCH (c:AtelierCustomer {graph_key:$key}) SET c.active=$active, c.cold_start=$cold, '
           'c.generation=$generation, c.fingerprint=$fingerprint', key=key, active=payload['active'],
           cold=payload['cold_start'], generation=generation, fingerprint=row['fingerprint']).consume()
    for evidence in payload['evidence']:
        params = dict(key=key, owner=OWNER, source=evidence['source'], evidence_key=evidence['key'])
        if 'product_id' in evidence:
            relationship = 'PURCHASED' if evidence['source'] == 'delivered_paid' else 'FAVORITED'
            found = tx.run('MATCH (c:AtelierCustomer {graph_key:$key}), (p:Product {product_id:$product_id}) '
                   f'MERGE (c)-[r:{relationship} {{evidence_key:$evidence_key}}]->(p) '
                   'SET r.projection_owner=$owner, r.source=$source, r.quantity=$quantity RETURN count(r) AS count',
                   **params, product_id=evidence['product_id'], quantity=evidence['quantity']).single()
            if found['count'] != 1:
                raise ValueError('Product graph identity missing or ambiguous')
        for dimension, value in evidence['preferences'].items():
            tx.run('MATCH (c:AtelierCustomer {graph_key:$key}) '
                   'MERGE (p:AtelierPreference {dimension:$dimension, value_id:$value}) '
                   'SET p.projection_owner=$owner '
                   'MERGE (c)-[r:PREFERS {evidence_key:$evidence_key}]->(p) '
                   'SET r.projection_owner=$owner, r.source=$source',
                   **params, dimension=dimension, value=value).consume()


def main():
    rows = json.load(sys.stdin)
    with GraphDatabase.driver(os.getenv('NEO4J_URI', 'bolt://neo4j:7687'),
                              auth=(os.getenv('NEO4J_USER', 'neo4j'), os.environ['NEO4J_PASSWORD'])) as driver:
        with driver.session(database=os.getenv('NEO4J_DATABASE', 'neo4j')) as session:
            session.run('CREATE CONSTRAINT atelier_customer_key IF NOT EXISTS FOR (c:AtelierCustomer) REQUIRE c.graph_key IS UNIQUE').consume()
            session.run('CREATE CONSTRAINT atelier_preference_key IF NOT EXISTS FOR (p:AtelierPreference) REQUIRE (p.dimension,p.value_id) IS UNIQUE').consume()
            for row in rows:
                session.execute_write(project, row)
            # Remove only managed, unreferenced preferences after source removal.
            session.run('MATCH (p:AtelierPreference {projection_owner:$owner}) WHERE NOT (p)--() DELETE p', owner=OWNER).consume()
    print(json.dumps([{'graph_key': r['graph_key'], 'fingerprint': r['fingerprint']} for r in rows]))


if __name__ == '__main__':
    main()
